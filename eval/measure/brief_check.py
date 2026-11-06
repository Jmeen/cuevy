"""S3 completion check on real decks (02 10절 S3): page states, how many keypoint quotes match
their page, and how long a deck takes to get ready (01 F3: within 3 minutes).

    .venv/Scripts/python.exe eval/measure/brief_check.py deck1.pdf [deck2.pdf …]

Runs the product's own preparation (server/training.py) with the real key, in a throwaway
data folder, and prints what the home screen would show.
"""

import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.environ["CUEVY_DATA"] = tempfile.mkdtemp(prefix="cuevy-brief-")

from server import db, deck, settings, training  # noqa: E402

ACCOUNT = "measure"


async def one(path):
    data = Path(path).read_bytes()
    deck_id, _ = deck.add(ACCOUNT, Path(path).name, data)
    started = time.monotonic()
    await training.prepare(ACCOUNT, deck_id, data)
    seconds = time.monotonic() - started
    item = next(d for d in deck.listing(ACCOUNT) if d["id"] == deck_id)
    brief = item["brief"] or {}
    keypoints = brief.get("keypoints", [])
    verified = sum(1 for k in keypoints if k["verified"])
    print(f"\n== {item['name']} · {item['page_count']}쪽 · {seconds:.1f}초 · 쪽 상태 {item['pages']}")
    if item["error"] or item["warning"]:
        print("  ", item["error"] or "", item["warning"] or "")
    print(f"  키포인트 {len(keypoints)}개, 인용 일치 {verified}/{len(keypoints)}")
    for k in keypoints:
        print(f"   {'✓' if k['verified'] else '✗'} p.{k['page']} {k['text']}  “{k['quote'][:60]}”")
    print(f"  예상 질문 {len(brief.get('questions', []))}개")
    for q in brief.get("questions", []):
        print(f"   - {q['question']}  ({'p.' + str(q['page']) if q['page'] else '덱에 없음'})")
    print("  목표 제안: " + json.dumps(brief.get("goals", []), ensure_ascii=False))
    with db.account(ACCOUNT) as connection:
        for row in connection.execute("SELECT no, status, substr(text, 1, 200) AS text FROM pages WHERE deck_id = ? "
                                      "AND source = 'ai'", (deck_id,)):
            print(f"  AI가 읽은 p.{row['no']}: {row['text']!r}")
    return seconds, verified, len(keypoints)


async def main(paths):
    print(f"모델 {settings.TEXT_MODEL}")
    results = [await one(path) for path in paths]
    total_v, total_k = sum(r[1] for r in results), sum(r[2] for r in results)
    print(f"\n합계: 덱 {len(results)}개, 최장 {max(r[0] for r in results):.1f}초, "
          f"키포인트 인용 일치율 {total_v}/{total_k} ({(total_v / total_k if total_k else 0):.0%})")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
