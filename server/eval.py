"""Measure goal tracking on a labelled conversation (02 6.5, 01 8.3 Gate 1).

    python -m server.eval pack.json [--without D,N] [--json]

A pack is one role-play with the speaker of every turn and the human answer for every goal:

    {"goals": [{"id": "budget", "label": "예산", "question": "…", "done_when": "…"}],
     "deck": ["page text", …],                       # optional, for signal D and answer cards
     "turns": [{"seq": 1, "t": 0.0, "speaker": "seller", "text": "…", "rms_db": -20}],
     "shown": [{"t": 12.0, "text": "…"}],             # what the screen showed (signal S)
     "truth": {"budget": "secured", "timeline": "partial"}}

It runs what the product runs, with the real model: the four signals, ``track`` on 45-second
stretches with the code checks, then ``wrapup`` on the whole talk. It reports "secured"
precision and recall for both, the answers that leaned on a seller turn, the seller turns
that would have opened an answer card, and per signal how many seller and customer turns it
marked. ``--without`` turns signals off to see what each one adds.

The pack is the golden set: written by someone other than the implementer, frozen before the
change it measures (02 6.5). ``eval/sample-pack.json`` only shows the format.
"""

import argparse
import asyncio
import json
import sys

from server import answer_tracking, detect, llm, search, settings, tasks
from server.answer_tracking import STATUSES, check

WINDOW_S = settings.TRACK_EVERY_S


def tag_turns(pack, without=()):
    goals = pack["goals"]
    pages = [{"id": f"p{i + 1}", "label": f"p.{i + 1}", "text": text} for i, text in enumerate(pack.get("deck", []))]
    trigrams = detect.deck_grams(pages)
    shown = pack.get("shown", [])
    turns, earlier_rms = [], []
    for raw in pack["turns"]:
        recent = [item["text"] for item in shown if 0 <= raw["t"] - item["t"] <= settings.SHOWN_WINDOW_S]
        found, asked = detect.tags(raw["text"], recent, goals, trigrams, raw.get("rms_db"), earlier_rms)
        earlier_rms.append(raw.get("rms_db"))
        found = [tag for tag in found if tag not in without]
        turns.append({"seq": raw["seq"], "t_start": raw["t"], "text": raw["text"], "tags": "".join(found),
                      "speaker": raw.get("speaker", ""), "asked": asked if "G" in found else []})
    return turns, pages


def _apply(state, proposals, window):
    """In memory, the same rules as ``answer_tracking.apply``."""
    used = []
    for proposal in proposals if isinstance(proposals, list) else []:
        goal = state.get(str(proposal.get("id", ""))) if isinstance(proposal, dict) else None
        if goal is None:
            continue
        update, _ = check(proposal, goal, window)
        if update and STATUSES.index(update["status"]) >= STATUSES.index(goal["status"]):
            goal.update(update)
            used.append(update["seq"])
    return used


async def run(pack, without=()):
    turns, pages = tag_turns(pack, without)
    state = {goal["id"]: {**goal, "status": "open", "summary": "", "seq": None, "asked_seq": None, "user_edited": False}
             for goal in pack["goals"]}
    for turn in turns:
        for goal_id in turn["asked"]:
            if state[goal_id]["asked_seq"] is None:
                state[goal_id]["asked_seq"] = turn["seq"]
    evidence = []
    start, done = 0, 0
    while start < len(turns):
        end = start
        while end < len(turns) and turns[end]["t_start"] - turns[start]["t_start"] < WINDOW_S:
            end += 1
        new = turns[start:end]
        window = [t for t in turns[:start] if t["t_start"] >= new[0]["t_start"] - settings.TRACK_OVERLAP_S] + new
        reply = answer_tracking.parse(await llm.complete(tasks.track(list(state.values()), window, new[0]["seq"]), 800))
        evidence += _apply(state, reply.get("goals"), window)
        start, done = end, done + 1
    during = {goal_id: goal["status"] for goal_id, goal in state.items()}
    reply = answer_tracking.parse(await llm.complete(tasks.wrapup(list(state.values()), turns), 1500))
    evidence += _apply(state, reply.get("goals"), turns)
    final = {goal_id: goal["status"] for goal_id, goal in state.items()}
    return report(pack, turns, pages, during, final, evidence, done)


def _precision_recall(judged, truth):
    said = {goal for goal, status in judged.items() if status == "secured"}
    real = {goal for goal, status in truth.items() if status == "secured"}
    precision = len(said & real) / len(said) if said else None
    recall = len(said & real) / len(real) if real else None
    return precision, recall


def report(pack, turns, pages, during, final, evidence, calls):
    speaker = {turn["seq"]: turn["speaker"] for turn in turns}
    index = search.Index(pages) if pages else None
    cards_on_mine = 0
    for turn in turns:
        if turn["speaker"] != "seller":
            continue
        best = search.context_pages(pages, turn["text"], "", index)[1] if pages else 0.0
        cards_on_mine += detect.answer_candidate(turn["text"], turn["tags"], best)
    signals = {tag: {"seller": sum(1 for t in turns if tag in t["tags"] and t["speaker"] == "seller"),
                     "customer": sum(1 for t in turns if tag in t["tags"] and t["speaker"] != "seller")}
               for tag in "SGDN"}
    truth = pack.get("truth", {})
    result = {"track_calls": calls, "during": dict(zip(("precision", "recall"), _precision_recall(during, truth))),
              "final": dict(zip(("precision", "recall"), _precision_recall(final, truth))),
              "seller_evidence": sum(1 for seq in evidence if speaker.get(seq) == "seller"),
              "cards_on_seller_turns": cards_on_mine, "signals": signals,
              "goals": {goal: {"truth": truth.get(goal), "during": during[goal], "final": final[goal]} for goal in final}}
    return result


def _show(result):
    def ratio(value):
        return "-" if value is None else f"{value:.2f}"
    lines = [f"track 호출 {result['track_calls']}회",
             f"확보 정밀도/재현율  미팅 중 {ratio(result['during']['precision'])}/{ratio(result['during']['recall'])}"
             f"  최종 {ratio(result['final']['precision'])}/{ratio(result['final']['recall'])}  (목표 ≥0.85 / ≥0.70)",
             f"판매자 발화를 근거로 쓴 답 {result['seller_evidence']}건 (목표 ≤1)",
             f"판매자 발화에 뜰 답변 카드 {result['cards_on_seller_turns']}건 (목표 ≤1)",
             "신호별 표시 (판매자/고객): " + ", ".join(f"{tag} {v['seller']}/{v['customer']}" for tag, v in result["signals"].items()),
             "항목: " + ", ".join(f"{goal} 정답 {v['truth']} · 미팅 중 {v['during']} · 최종 {v['final']}"
                                  for goal, v in result["goals"].items())]
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("pack")
    parser.add_argument("--without", default="", help="signals to switch off, e.g. D,N")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    with open(args.pack, encoding="utf-8") as handle:
        pack = json.load(handle)
    without = tuple(tag.strip().upper() for tag in args.without.split(",") if tag.strip())
    try:
        result = asyncio.run(run(pack, without))
    except RuntimeError as exc:  # no API key, mostly
        sys.stderr.write(f"평가를 돌릴 수 없어요: {exc}\n")
        return 2
    sys.stdout.write((json.dumps(result, ensure_ascii=False, indent=2) if args.json else _show(result)) + "\n")


if __name__ == "__main__":
    sys.exit(main())
