"""Model latency of the text tasks with the real key, without audio (02 5.2 step 5, 5.3, 5.4).

    .venv/Scripts/python.exe eval/measure/text_latency.py [--runs 3]

Uses the measuring deck (eval/measure/deck.pdf) and role-play (roleplay-ko.json) and the same
prompts as the product: ``answer`` (time to the first answer line and to the end, whether the
line passed the grounding check), ``translate`` and ``track``. Prints p50/p95 per task.
"""

import argparse
import asyncio
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from server import answer_tracking, deck, llm, rag, search, settings, tasks  # noqa: E402

HERE = Path(__file__).resolve().parent
PACE_S = 5.0  # between calls: a free-tier key allows 15 a minute per model
QUESTIONS = ["SSO 되나요?", "감사 로그는 얼마나 보관돼요?", "설치형으로도 쓸 수 있나요?", "Enterprise 플랜 가격이 얼마예요?",
             "HubSpot이랑 연동되나요?", "도입하는 데 얼마나 걸려요?", "데이터는 어디에 저장돼요?", "모바일 앱도 있나요?"]
ENGLISH = ["Do you support single sign-on with SAML?", "How long do you keep the audit logs?",
           "Our budget for this is around fifty thousand dollars a year."]


def pages():
    texts = deck._pages((HERE / "deck.pdf").read_bytes())
    return [{"id": f"d1-{no}", "label": f"deck.pdf p.{no}", "text": text, "deck": "measure", "no": no}
            for no, text in enumerate(texts, start=1)]


def quantiles(values):
    if not values:
        return "-"
    ordered = sorted(values)
    p95 = ordered[min(len(ordered) - 1, round(0.95 * (len(ordered) - 1)))]
    return f"p50 {statistics.median(ordered):.2f}s  p95 {p95:.2f}s  (n={len(ordered)})"


async def one_answer(knowledge, question):
    index = search.Index(knowledge)
    chosen, _ = search.context_pages(knowledge, question, "", index)
    lines, first, verdict = [], None, None

    async def publish(name, data):
        nonlocal first, verdict
        if name == "card_start":
            verdict = data["verdict"]
        if name == "card_line" and data["kind"] == "answer" and first is None:
            first = time.monotonic() - started
        if name == "card_line":
            lines.append(f"{data['kind']}: {data['text']}")

    def store(*_args):
        pass

    started = time.monotonic()
    card, total = await rag.answer(store, publish, 1, question, chosen, [{"seq": 1, "text": question, "tags": ""}],
                                   deadline=30)
    return {"question": question, "verdict": card.verdict, "status": "grounded" if card.answer_lines else "none/dropped",
            "first_line_s": first, "total_s": total, "lines": lines}


async def main(runs):
    knowledge = pages()
    print(f"덱 {len(knowledge)}쪽, 모델 {settings.TEXT_MODEL}, 전체 넣기 {search.estimated_tokens(knowledge)}토큰 추정")
    firsts, totals, results = [], [], []
    for _ in range(runs):
        for question in QUESTIONS:
            await asyncio.sleep(PACE_S)
            result = await one_answer(knowledge, question)
            results.append(result)
            if result["first_line_s"] is not None:
                firsts.append(result["first_line_s"])
            totals.append(result["total_s"])
    print(f"answer 첫 줄  {quantiles(firsts)}")
    print(f"answer 완료   {quantiles(totals)}")
    for result in results[: len(QUESTIONS)]:
        print(f"  {result['question']} → {result['verdict']} / {result['status']} / "
              f"{(result['first_line_s'] or 0):.2f}s  {' | '.join(result['lines'])}")

    times = []
    for _ in range(runs):
        for text in ENGLISH:
            await asyncio.sleep(PACE_S)
            started = time.monotonic()
            translated = await llm.complete(tasks.translate(text, "en", "ko"), 200)
            times.append(time.monotonic() - started)
    print(f"translate     {quantiles(times)}   예: {translated.strip()}")

    play = json.loads((HERE / "roleplay-ko.json").read_text(encoding="utf-8"))
    goals = answer_tracking.normalize_goals(play["goals"])
    goals = [{**goal, "status": "open", "summary": ""} for goal in goals]
    turns = [{"seq": i + 1, "text": turn["text"], "tags": "", "t_start": i * 5.0} for i, turn in enumerate(play["turns"])]
    times = []
    for _ in range(runs):
        await asyncio.sleep(PACE_S)
        started = time.monotonic()
        reply = await llm.complete(tasks.track(goals, turns, 1), 800)
        times.append(time.monotonic() - started)
    print(f"track(17턴)   {quantiles(times)}")
    parsed = answer_tracking.parse(reply)
    print("  track 제안: " + json.dumps(parsed, ensure_ascii=False)[:600])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--pace", type=float, default=PACE_S)
    args = parser.parse_args()
    PACE_S = args.pace
    asyncio.run(main(args.runs))
