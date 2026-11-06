import pytest
from fastapi.testclient import TestClient

from server import app as app_module
from server import conversation_pipeline, llm, settings


class FakeBackend:
    """Answers by rules the test sets: ``stream_text`` for cards, ``translation`` for
    translation, ``track_reply`` and ``wrapup_reply`` for goal tracking. ``prompts`` has the
    card prompts, ``completions`` every other one."""

    def __init__(self):
        self.stream_text = "V: notq\n"
        self.stream_delay = 0.0
        self.prompts = []
        self.translation = "번역문"
        self.track_reply = "{}"
        self.wrapup_reply = "{}"
        self.brief_reply = "{}"
        self.page_text = "(없음)"
        self.completions = []
        self.pdf_reads = 0

    async def stream(self, prompt, max_tokens):
        import asyncio
        self.prompts.append(prompt)
        for line in self.stream_text.splitlines(keepends=True):
            if self.stream_delay:
                await asyncio.sleep(self.stream_delay)
            yield line

    async def complete(self, prompt, max_tokens):
        self.completions.append(prompt)
        if "[번역할 발화]" in prompt:
            return self.translation
        if "\n[덱]\n" in prompt:
            return self.brief_reply
        return self.wrapup_reply if "[전체 대화]" in prompt else self.track_reply

    async def read_pdf(self, pdf, prompt, max_tokens):
        assert pdf.startswith(b"%PDF")
        self.pdf_reads += 1
        return self.page_text

    def live_token(self, config):
        self.live_config = config
        return "auth_tokens/test"


@pytest.fixture
def fake(monkeypatch, tmp_path):
    backend = FakeBackend()
    monkeypatch.setattr(llm, "backend", backend)
    monkeypatch.setattr(settings, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(settings, "DEV_TOKENS", {"token-a": "alice", "token-b": "bob"})
    conversation_pipeline._live.clear()
    return backend


def login(client, token):
    response = client.post("/v1/login", json={"token": token})
    assert response.status_code == 200, response.text


@pytest.fixture
def client(fake):
    with TestClient(app_module.app, base_url="https://testserver") as test_client:
        login(test_client, "token-a")
        yield test_client


@pytest.fixture
def other(fake):
    with TestClient(app_module.app, base_url="https://testserver") as test_client:
        login(test_client, "token-b")
        yield test_client


def pdf(pages):
    """A minimal PDF whose pages carry the given ASCII text."""
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", None,
               "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for text in pages:
        content = f"BT /F1 12 Tf 40 700 Td ({text}) Tj ET".encode()
        objects.append(f"<< /Length {len(content)} >>\nstream\n{content.decode()}\nendstream")
        content_no = len(objects)
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {content_no} 0 R "
                       "/Resources << /Font << /F1 3 0 R >> >> >>")
        kids.append(f"{len(objects)} 0 R")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{offset:010d} 00000 n \n" for offset in offsets).encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)
