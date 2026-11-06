"""Goal answers (02 5.4, 6.1-6.3): the signals that mark the seller's own talk, the checks a
proposed answer must pass, the coach's rules, and the whole path through the API."""

import json
import time

from conftest import pdf

from server import answer_tracking, coach, detect, settings
from server.answer_tracking import check

GOAL = {"id": "budget", "label": "예산", "question": "올해 이 영역 예산은 어느 정도로 보고 계세요?",
        "status": "open", "asked_seq": None, "user_edited": False}


def turn(seq, text, tags="", t=None):
    return {"seq": seq, "text": text, "tags": tags, "t_start": 1000.0 + seq * 5 if t is None else t}


def proposal(seq, quote, status="secured", summary=None):
    return {"id": "budget", "status": status, "seq": seq, "quote": quote, "summary": summary or quote[:20]}


# Signals -----------------------------------------------------------------------------------

def test_goal_question_is_marked_g():
    found, asked = detect.tags("올해 이 영역 예산은 어느 정도로 보고 계세요", [], [GOAL])
    assert found == ["G"] and asked == ["budget"]
    assert detect.tags("예산은 한 오천만 원 정도 잡혀 있어요", [], [GOAL]) == ([], [])


def test_product_explanation_is_marked_d_but_a_customer_saying_저희_is_not():
    deck = detect.deck_grams([{"text": "SSO는 SAML 2.0을 지원하며 Enterprise 플랜에 포함됩니다. 감사 로그는 1년 보관합니다."}])
    assert "D" in detect.tags("저희 제품은 SSO는 SAML 2.0을 지원하며 Enterprise 플랜에 포함됩니다", [], (), deck)[0]
    assert "D" not in detect.tags("저희 회사는 지금 엑셀로 관리하고 있어요", [], (), deck)[0]
    assert "D" not in detect.tags("SSO 되나요?", [], (), deck)[0]


def test_near_voice_only_when_switched_on(monkeypatch):
    earlier = [-20, -21, -19, -22, -20, -40, -41, -39, -42, -40]
    assert "N" not in detect.tags("내년 상반기에 하려고요", [], rms_db=-20, earlier_rms=earlier)[0]
    monkeypatch.setattr(settings, "NEAR_VOICE", True)
    assert "N" in detect.tags("내년 상반기에 하려고요", [], rms_db=-20, earlier_rms=earlier)[0]
    assert "N" not in detect.tags("내년 상반기에 하려고요", [], rms_db=-40, earlier_rms=earlier)[0]


def test_goal_question_never_becomes_an_answer_card():
    assert not detect.answer_candidate("올해 예산은 어느 정도로 보고 계세요?", "G", 0)


# Checks (6.3) ------------------------------------------------------------------------------

def test_a_customer_answer_passes():
    turns = [turn(1, "올해 이 영역 예산은 어느 정도로 보고 계세요?", "G"), turn(2, "올해는 5천만 원 정도 잡혀 있어요")]
    update, reason = check(proposal(2, "5천만 원 정도 잡혀 있어요", summary="올해 5천만 원"), GOAL, turns)
    assert reason is None and update["status"] == "secured" and update["summary"] == "올해 5천만 원"


def test_what_the_checks_refuse():
    turns = [turn(1, "올해 예산은 어느 정도로 보고 계세요?", "G"), turn(2, "저희 제품은 월 50만원입니다", "D"),
             turn(3, "월 50만원이요? 그 정도면 괜찮네요"), turn(4, "좋네요 만약 도입한다면 내년이겠죠"),
             turn(5, "내년 상반기에 편성할 것 같아요")]
    goal = {**GOAL, "asked_seq": 1}
    assert check(proposal(9, "없는 턴"), goal, turns)[1] == "unknown_seq"
    assert check(proposal(5, "올해 확정됐어요"), goal, turns)[1] == "quote_not_in_turn"
    assert check(proposal(2, "월 50만원입니다"), goal, turns)[1] == "seller_turn"
    assert check(proposal(1, "올해 예산은 어느 정도로"), {**goal, "asked_seq": None},
                 [{**turns[0], "tags": ""}])[1] == "goal_question"
    assert check(proposal(4, "만약 도입한다면 내년이겠죠"), goal, turns)[1] == "not_evidence"
    assert check(proposal(3, "월 50만원이요"), goal, turns)[1] == "echoed_number"
    assert check(proposal(5, "내년 상반기에 편성할 것 같아요", status="partial"), goal, turns)[1] is None


def test_a_near_voice_is_at_most_partial_and_a_made_up_number_is_not_summarised():
    turns = [turn(1, "예산은 내년에 정해질 거예요", "N")]
    update, _ = check(proposal(1, "예산은 내년에 정해질 거예요", summary="예산 3천만 원"), GOAL, turns)
    assert update["status"] == "partial" and update["summary"] == "예산은 내년에 정해질 거예요"[:settings.SUMMARY_CHARS]


def test_parse_takes_json_with_or_without_a_fence():
    assert answer_tracking.parse('```json\n{"goals": []}\n```') == {"goals": []}
    assert answer_tracking.parse("잘 모르겠어요") == {}


# Coach -------------------------------------------------------------------------------------

def goals(**status):
    return [{"id": key, "label": key, "question": f"{key} 질문은요?", "status": value, "user_edited": False}
            for key, value in status.items()]


def test_coach_does_not_repeat_within_three_minutes_and_skips_secured_goals():
    c = coach.Coach(planned_end=None)
    board = goals(budget="open", timeline="secured")
    assert c.offer({"goal": "timeline", "question": "언제 도입하세요?"}, board, 0) is None
    assert c.offer({"goal": "budget", "question": "예산은 어느 정도세요?"}, board, 0)["goal"] == "budget"
    c.current = None
    assert c.offer({"goal": "budget", "question": "예산은 어느 정도세요?"}, board, 100) is None
    assert c.offer({"goal": "budget", "question": "예산은 어느 정도세요?"}, board, 200)


def test_saying_the_suggestion_marks_it_asked():
    c = coach.Coach(planned_end=None)
    c.offer({"goal": "budget", "question": "예산은 어느 정도로 보고 계세요?"}, goals(budget="open"), 0)
    assert c.heard("SSO 되나요?") is None
    assert c.heard("예산은 어느 정도로 보고 계세요") == "budget" and c.current is None


def test_ten_minutes_before_the_end_the_first_open_goal_comes_once():
    c = coach.Coach(planned_end=3600)
    board = goals(budget="secured", timeline="open", pain="open")
    assert c.emphasis(board, 2000) is None
    first = c.emphasis(board, 3100)
    assert first["goal"] == "timeline" and first["emphasis"]
    assert c.emphasis(board, 3200) is None


# Through the API ---------------------------------------------------------------------------

def wait(predicate, seconds=3.0):
    deadline = time.time() + seconds
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def say(client, meeting, seq, text):
    now = time.time()
    response = client.post(f"/v1/meetings/{meeting}/turns", json={
        "seq": seq, "text": text, "t_start": now - 1.2, "t_end": now - 0.2, "sent_at": now, "clock_offset": 0.0})
    assert response.status_code == 204, response.text


def quick(monkeypatch):
    monkeypatch.setattr(settings, "TRACK_LULL_S", 0.05)
    monkeypatch.setattr(settings, "TRACK_MIN_GAP_S", 0.0)


def test_no_goals_given_means_the_default_five(client):
    meeting = client.post("/v1/meetings", json={"notice_ok": True}).json()["id"]
    snapshot = client.get(f"/v1/meetings/{meeting}").json()
    assert [goal["label"] for goal in snapshot["goals"]] == ["예산", "도입 시기", "결정 과정", "현재 쓰는 도구", "가장 큰 문제"]
    assert snapshot["gauge"] == {"secured": 0, "total": 5, "percent": 0}


def test_a_quiet_room_triggers_track_and_a_checked_answer_fills_the_board(client, fake, monkeypatch):
    quick(monkeypatch)
    meeting = client.post("/v1/meetings", json={"notice_ok": True, "goals": [
        {"label": "예산", "question": "올해 예산은 어느 정도로 보고 계세요?", "done_when": "금액 범위"}]}).json()["id"]
    say(client, meeting, 1, "올해 예산은 어느 정도로 보고 계세요?")
    fake.track_reply = json.dumps({
        "goals": [{"id": "g1", "status": "secured", "summary": "올해 5천만 원", "seq": 2, "quote": "5천만 원 정도 잡혀 있어요"}],
        "next": {"goal": "g1", "question": "예산은 누가 승인하세요?"}}, ensure_ascii=False)
    say(client, meeting, 2, "올해는 5천만 원 정도 잡혀 있어요")
    assert wait(lambda: client.get(f"/v1/meetings/{meeting}").json()["gauge"]["secured"] == 1)
    goal = client.get(f"/v1/meetings/{meeting}").json()["goals"][0]
    assert goal["asked_seq"] == 1 and goal["summary"] == "올해 5천만 원" and goal["seq"] == 2
    prompt = next(p for p in fake.completions if "[새 대화]" in p)
    assert "[목표질문] 올해 예산은" in prompt
    # a secured goal is not suggested
    assert client.get(f"/v1/meetings/{meeting}").json()["suggestion"] is None


def test_the_seller_explaining_is_never_the_answer_and_edits_stick(client, fake, monkeypatch):
    quick(monkeypatch)
    meeting = client.post("/v1/meetings", json={"notice_ok": True, "goals": [
        {"label": "현재 도구", "question": "지금은 어떤 도구를 쓰세요?"}]}).json()["id"]
    fake.track_reply = json.dumps({"goals": [{"id": "g1", "status": "secured", "summary": "x", "seq": 1,
                                              "quote": "저희 제품은 클라우드로 제공합니다"}]}, ensure_ascii=False)
    client.post(f"/v1/meetings/{meeting}/shown", json={"texts": ["저희 제품은 클라우드로 제공합니다"]})
    say(client, meeting, 1, "저희 제품은 클라우드로 제공합니다")
    assert wait(lambda: any("[새 대화]" in p for p in fake.completions))
    time.sleep(0.1)
    assert client.get(f"/v1/meetings/{meeting}").json()["goals"][0]["status"] == "open"
    assert client.post(f"/v1/meetings/{meeting}/goals/g1", json={"status": "partial"}).status_code == 204
    fake.track_reply = json.dumps({"goals": [{"id": "g1", "status": "secured", "summary": "엑셀", "seq": 2,
                                              "quote": "엑셀로 관리해요"}]}, ensure_ascii=False)
    say(client, meeting, 2, "지금은 엑셀로 관리해요")
    time.sleep(0.3)
    goal = client.get(f"/v1/meetings/{meeting}").json()["goals"][0]
    assert goal["status"] == "partial" and goal["user_edited"]


def test_the_suggestion_is_published_and_said_aloud_it_is_asked(client, fake, monkeypatch):
    quick(monkeypatch)
    meeting = client.post("/v1/meetings", json={"notice_ok": True, "goals": [
        {"label": "결정", "question": "결정은 누가 하세요?"}]}).json()["id"]
    fake.track_reply = json.dumps({"next": {"goal": "g1", "question": "팀장님 검토 뒤엔 누가 정하세요?"}}, ensure_ascii=False)
    say(client, meeting, 1, "팀장님이 먼저 검토하실 거예요")
    assert wait(lambda: client.get(f"/v1/meetings/{meeting}").json()["suggestion"])
    say(client, meeting, 2, "팀장님 검토 뒤엔 누가 정하세요")
    snapshot = client.get(f"/v1/meetings/{meeting}").json()
    assert snapshot["suggestion"] is None and snapshot["goals"][0]["asked_seq"] == 2


def test_lite_meeting_tracks_nothing(client, fake, monkeypatch):
    quick(monkeypatch)
    meeting = client.post("/v1/meetings", json={"notice_ok": True, "coaching": False}).json()["id"]
    say(client, meeting, 1, "올해는 5천만 원 정도 잡혀 있어요")
    time.sleep(0.2)
    assert fake.completions == []
    client.post(f"/v1/meetings/{meeting}/end")
    time.sleep(0.1)
    assert fake.completions == []


def test_wrapup_at_the_end_settles_goals_and_next_questions(client, fake):
    meeting = client.post("/v1/meetings", json={"notice_ok": True, "goals": [
        {"label": "예산", "question": "예산은요?"}, {"label": "시기", "question": "언제쯤이세요?"}]}).json()["id"]
    say(client, meeting, 1, "내년 1분기에 도입하려고 해요")
    fake.wrapup_reply = json.dumps({
        "goals": [{"id": "g2", "status": "secured", "summary": "내년 1분기", "seq": 1, "quote": "내년 1분기에 도입하려고 해요"}],
        "next_questions": [{"goal": "g1", "question": "예산 범위는 어느 정도세요?"}, {"goal": "g2", "question": "버림"}]},
        ensure_ascii=False)
    assert client.post(f"/v1/meetings/{meeting}/end").status_code == 204
    assert wait(lambda: client.get(f"/v1/meetings/{meeting}").json()["goals"][0]["final"])
    first, second = client.get(f"/v1/meetings/{meeting}").json()["goals"]
    assert second["status"] == "secured" and first["next_question"] == "예산 범위는 어느 정도세요?"
    assert second["next_question"] == ""


def test_answer_prompt_gets_the_goals_still_open(client, fake, monkeypatch):
    deck_id = client.put("/v1/decks?name=a.pdf", content=pdf(["SSO supports SAML 2.0 on the Enterprise plan for all users"])).json()["id"]
    meeting = client.post("/v1/meetings", json={"notice_ok": True, "deck_ids": [deck_id], "goals": [
        {"label": "예산", "question": "예산은요?"}]}).json()["id"]
    say(client, meeting, 1, "SSO 되나요?")
    assert wait(lambda: fake.prompts)
    assert "예산: 예산은요?" in fake.prompts[-1]


def test_a_number_with_another_unit_is_not_an_echo():
    """11-06 실측: "1분기" was refused because the seller had said "1년간" earlier."""
    turns = [turn(9, "감사 로그는 1년간 보관되고 요청하시면 연장할 수 있습니다", "D"), turn(15, "내년 1분기 안에는 시작하고 싶어요")]
    timeline = {**GOAL, "id": "timeline", "question": "언제쯤 도입을 생각하고 계세요?"}
    update, reason = check({**proposal(15, "내년 1분기 안에는 시작하고 싶어요"), "id": "timeline"}, timeline, turns)
    assert reason is None and update["seq"] == 15


def test_a_korean_summary_of_an_english_answer_is_checked_on_its_translation():
    """11-06 실측: "5만 달러" was not in "$50,000", so the summary fell back to cut English."""
    turns = [{**turn(5, "Our budget for this is around $50,000 a year."), "translation": "이에 대한 예산은 연간 약 5만 달러 정도입니다."}]
    update, _ = check(proposal(5, "around $50,000 a year", summary="연간 약 5만 달러"), GOAL, turns)
    assert update["summary"] == "연간 약 5만 달러"
    update, _ = check(proposal(5, "around $50,000 a year", summary="연간 약 7만 달러"), GOAL, turns)
    assert update["summary"] == "around $50,000 a year"
