"""The next question (01 기능 4, 02 5.4): when the suggestion that ``track`` made may go on the
screen. No model call here.

- only for a goal not secured yet, and not one the person settled by hand;
- the same question is not shown again within three minutes;
- once the seller says the suggested question (it matches what was on screen), the goal is
  marked asked and the suggestion leaves;
- ten minutes before the planned end, the first goal still open is put forward once.

Whether it replaces what is on the card right now (an answer being read, the customer still
talking) is the page's call (web/js/card.js): the browser sees speech and the card.
"""

from server import detect, settings


class Coach:
    def __init__(self, planned_end):
        self.planned_end = planned_end
        self.current = None        # {"goal", "label", "question", "emphasis"}
        self.shown_at = {}         # question (compact) → when it was suggested
        self.emphasized = False

    @staticmethod
    def _key(question):
        return "".join(detect.normalized(question).split()).rstrip("?.")

    def _open(self, goals, goal_id):
        goal = next((goal for goal in goals if goal["id"] == goal_id), None)
        if goal is None or goal["status"] == "secured" or goal["user_edited"]:
            return None
        return goal

    def offer(self, proposal, goals, now):
        """A suggestion to publish, or None."""
        if not isinstance(proposal, dict):
            return None
        goal = self._open(goals, str(proposal.get("goal", "")))
        question = detect.normalized(proposal.get("question", ""))
        if goal is None or not question or len(question) > settings.FOLLOW_UP_CHARS * 1.5:
            return None
        return self._put(goal, question, now, emphasis=False)

    def _put(self, goal, question, now, emphasis):
        key = self._key(question)
        if self.current and self._key(self.current["question"]) == key:
            return None
        if not emphasis and now - self.shown_at.get(key, -1e9) < settings.SUGGEST_REPEAT_S:
            return None
        self.shown_at[key] = now
        self.current = {"goal": goal["id"], "label": goal["label"], "question": question, "emphasis": emphasis}
        return self.current

    def heard(self, text):
        """The goal whose suggested question the seller just said, or None."""
        if self.current and detect.containment(text, self.current["question"]) >= settings.SHOWN_MATCH:
            goal, self.current = self.current["goal"], None
            return goal
        return None

    def settle(self, goals):
        """Drop the suggestion once its goal is secured or edited. True if it went."""
        if self.current and self._open(goals, self.current["goal"]) is None:
            self.current = None
            return True
        return False

    def emphasis(self, goals, now):
        """Ten minutes before the planned end, once: the first goal still open."""
        if self.emphasized or not self.planned_end or now < self.planned_end - settings.EMPHASIS_BEFORE_END_S:
            return None
        self.emphasized = True
        goal = next((goal for goal in goals if goal["status"] == "open" and not goal["user_edited"]), None)
        return self._put(goal, goal["question"], now, emphasis=True) if goal else None
