"""The only module that imports the provider SDK. ``stream`` yields text pieces, ``complete``
returns the whole text. Tests replace ``backend`` with a fake of the same two methods."""

from server import settings


class GeminiBackend:
    def __init__(self):
        self._client = None

    def _get(self):
        if self._client is None:
            if not settings.GEMINI_API_KEY:
                raise RuntimeError("GEMINI_API_KEY is not set")
            from google import genai
            self._client = genai.Client(api_key=settings.GEMINI_API_KEY)
        return self._client

    @staticmethod
    def _config(max_tokens):
        from google.genai import types
        return types.GenerateContentConfig(
            max_output_tokens=max_tokens, temperature=0.2,
            thinking_config=types.ThinkingConfig(thinking_budget=0))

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

    def live_token(self, config):
        """An ephemeral token for the browser's Gemini Live connection (02 4.5)."""
        client = self._get()
        token = client.auth_tokens.create(config={**config, "http_options": {"api_version": "v1alpha"}})
        return token.name


backend = GeminiBackend()


def stream(prompt, max_tokens=300):
    return backend.stream(prompt, max_tokens)


async def complete(prompt, max_tokens=300):
    return await backend.complete(prompt, max_tokens)


def live_token(config):
    return backend.live_token(config)
