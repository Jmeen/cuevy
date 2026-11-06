"""What the seller tells the people in the room before Cuevy listens (01 F12), and the version
a meeting's confirmation is recorded against. The wording waits for the legal answers
(01 7절); changing it means a new version.
"""

VERSION = "2026-11-s4"
TEXT = ("오늘 미팅은 큐비(Cuevy)로 대화를 듣고 받아 적습니다. 녹음 파일은 남기지 않고, 받아 적은 글과 요약은 "
        "제 계정에 보관했다가 필요 없으면 지웁니다. 원하지 않으시면 말씀해 주세요. 바로 끄겠습니다.")


def current():
    return {"version": VERSION, "text": TEXT}
