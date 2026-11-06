"""The evaluation runner on the sample pack with a scripted model: the numbers it reports are
the ones the checks allow."""

import asyncio
import json
from pathlib import Path

from server import eval as evaluation
from server import llm

PACK = json.loads((Path(__file__).resolve().parent.parent / "eval" / "sample-pack.json").read_text(encoding="utf-8"))


class Scripted:
    """track proposes a seller turn (must be refused) and a customer answer; wrapup adds one more."""

    async def complete(self, prompt, max_tokens):
        if "[전체 대화]" in prompt:
            return json.dumps({"goals": [
                {"id": "timeline", "status": "secured", "summary": "내년 1분기", "seq": 11, "quote": "내년 1분기에 시작하고 싶어요"},
                {"id": "budget", "status": "secured", "summary": "월 100만원", "seq": 7, "quote": "월 100만원이요"}]},
                ensure_ascii=False)
        return json.dumps({"goals": [
            {"id": "current_tool", "status": "secured", "summary": "엑셀", "seq": 3, "quote": "엑셀로 팀별로 따로 관리하고 있어요"},
            {"id": "current_tool", "status": "secured", "summary": "x", "seq": 5, "quote": "저희 제품은 SSO를"}]},
            ensure_ascii=False)


def test_sample_pack_is_measured(monkeypatch):
    monkeypatch.setattr(llm, "backend", Scripted())
    result = asyncio.run(evaluation.run(PACK))
    assert result["goals"]["current_tool"] == {"truth": "secured", "during": "secured", "final": "secured"}
    assert result["goals"]["timeline"]["final"] == "secured"
    assert result["goals"]["budget"]["final"] == "open"   # the echoed seller number was refused
    assert result["final"] == {"precision": 1.0, "recall": 1.0}
    assert result["seller_evidence"] == 0
    assert result["signals"]["G"] == {"seller": 2, "customer": 0}
    assert result["signals"]["D"]["seller"] >= 1 and result["signals"]["D"]["customer"] == 0


def test_switching_a_signal_off_shows_in_the_counts(monkeypatch):
    monkeypatch.setattr(llm, "backend", Scripted())
    result = asyncio.run(evaluation.run(PACK, without=("D",)))
    assert result["signals"]["D"] == {"seller": 0, "customer": 0}
