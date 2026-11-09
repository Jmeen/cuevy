"""The only module that imports the provider SDK. ``stream`` yields text pieces, ``complete``
returns the whole text. Tests replace ``backend`` with a fake of the same two methods."""

from server import settings

THINKING_ROOM = 1024


class GeminiBackend:
    def __init__(self):
        self._key_client = None
        self._vertex_client = None

    def _key(self):
        """The Gemini Developer API with the key: Live tokens, and everything when no Vertex project is set."""
        if self._key_client is None:
            if not settings.GEMINI_API_KEY:
                raise RuntimeError("GEMINI_API_KEY is not set")
            from google import genai
            self._key_client = genai.Client(api_key=settings.GEMINI_API_KEY)
        return self._key_client

    def _get(self):
        """The client for the server's own model calls."""
        if not settings.VERTEX_PROJECT:
            return self._key()
        if self._vertex_client is None:
            from google import genai
            self._vertex_client = genai.Client(vertexai=True, project=settings.VERTEX_PROJECT,
                                               location=settings.VERTEX_LOCATION)
        return self._vertex_client

    @staticmethod
    def _config(max_tokens):
        """Thinking cannot be switched off on these models: "low" is the lowest level (a budget
        of 0 is refused with 400), and its tokens count against the output limit, so the limit
        gets room for them on top of the answer's own."""
        from google.genai import types
        return types.GenerateContentConfig(
            max_output_tokens=max_tokens + THINKING_ROOM, temperature=0.2,
            thinking_config=types.ThinkingConfig(thinking_level="low"),
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True))

    async def stream(self, prompt, max_tokens):
        client = self._get()
        response = await client.aio.models.generate_content_stream(
            model=settings.TEXT_MODEL, contents=prompt, config=self._config(max_tokens))
        async for chunk in response:
            if chunk.text:
                yield chunk.text

    async def complete(self, prompt, max_tokens):
        client = self._get()
        response = await client.aio.models.generate_content(
            model=settings.TEXT_MODEL, contents=prompt, config=self._config(max_tokens))
        return response.text or ""

    async def read_pdf(self, pdf, prompt, max_tokens):
        """The model reads one PDF page (page_read): text and tables of a page with no text layer."""
        from google.genai import types
        client = self._get()
        response = await client.aio.models.generate_content(
            model=settings.TEXT_MODEL, contents=[types.Part.from_bytes(data=pdf, mime_type="application/pdf"), prompt],
            config=self._config(max_tokens))
        return response.text or ""

    def live_token(self, config):
        """An ephemeral token for the browser's Gemini Live connection (02 4.5). Developer API only."""
        client = self._key()
        token = client.auth_tokens.create(config={**config, "http_options": {"api_version": "v1alpha"}})
        return token.name


backend = GeminiBackend()


def stream(prompt, max_tokens=300):
    return backend.stream(prompt, max_tokens)


async def complete(prompt, max_tokens=300):
    return await backend.complete(prompt, max_tokens)


async def read_pdf(pdf, prompt, max_tokens=1500):
    return await backend.read_pdf(pdf, prompt, max_tokens)


def live_token(config):
    return backend.live_token(config)
