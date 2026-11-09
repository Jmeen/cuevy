"""Every tunable number in one place. Product values are hypotheses (docs/01-product.md);
change them here, not in the modules that use them."""

import os
from pathlib import Path

def _load_env_file(path=Path(__file__).resolve().parent.parent / ".env"):
    """A local ``.env`` (git-ignored) for the developer's own keys. Real environment variables win."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        name, sep, value = line.strip().partition("=")
        if sep and name and not name.startswith("#"):
            os.environ.setdefault(name.strip().removeprefix("export ").strip(), value.strip().strip("\"'"))


_load_env_file()
DATA_DIR = Path(os.environ.get("CUEVY_DATA", Path(__file__).resolve().parent.parent / "data"))
WEB_DIR = Path(__file__).resolve().parent.parent / "web"

# Sign-in. S1 uses fixed development tokens ("token=account" pairs, comma separated);
# Google sign-in replaces this in S4.
DEV_TOKENS = dict(pair.split("=", 1) for pair in os.environ.get("CUEVY_DEV_TOKENS", "").split(",") if "=" in pair)
SESSION_COOKIE = "cuevy_session"
SESSION_DAYS = 30

# Models (02 8.1). The API key lives on the server only. With a Vertex project set, the
# server's own calls (cards, judging, deck reading, briefs) go to Vertex AI in that project,
# signed in as the machine's service account, so they are billed to its Cloud credits. The
# browser's Live token can only come from the Gemini Developer API, so it keeps the key.
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
VERTEX_PROJECT = os.environ.get("CUEVY_VERTEX_PROJECT", "")
VERTEX_LOCATION = os.environ.get("CUEVY_VERTEX_LOCATION", "global")
LIVE_MODEL = "gemini-3.5-transcribe-live"
TEXT_MODEL = "gemini-3.5-flash-lite"
LIVE_SAMPLE_RATE = 24000          # what the existing relay sends Gemini (cloud/gemini_live.py)
TOKEN_MINUTES = 12                # ephemeral token life and new-session window (02 4.5)
LANGUAGE_CODES = {"ko": "ko-KR", "en": "en-US", "ja": "ja-JP"}

# Deck (02 7.1)
MAX_DECK_BYTES = 50 * 1024 * 1024
MAX_PAGES = 120
MAX_DOC_CHARS = 200_000
THIN_PAGE_CHARS = 50              # a page with less text than this is "thin"
THIN_WARN_RATIO = 0.3             # warn when more than this share of pages is thin
PAGE_READ_AT_ONCE = 4             # thin pages read by the model at the same time (02 7.1)
BRIEF_PAGE_CHARS = 1500           # of each page given to deck_brief
BRIEF_TOTAL_CHARS = 40_000
KEYPOINTS_MAX, QUESTIONS_MAX, GOAL_SUGGESTIONS_MAX = 5, 10, 3

# Google Calendar, read only (02 4.3, 01 2.1): an OAuth client of type "Web application" whose
# redirect URI is PUBLIC_URL + /v1/calendar/callback. Without one the calendar is simply off.
GOOGLE_OAUTH_CLIENT_ID = os.environ.get("GOOGLE_OAUTH_CLIENT_ID", "")
GOOGLE_OAUTH_CLIENT_SECRET = os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET", "")
PUBLIC_URL = os.environ.get("CUEVY_PUBLIC_URL", "http://localhost:8791").rstrip("/")
CALENDAR_DAYS = 7

# The public server (an https address) refuses development tokens and hides the test tools
# (the ?replay audio file). CUEVY_TEST_TOOLS=1 shows them on a staging server.
PUBLIC = PUBLIC_URL.startswith("https://")
TEST_TOOLS = os.environ.get("CUEVY_TEST_TOOLS", "" if PUBLIC else "1") == "1"

# Limits (02 4.5, 01 F13): a month's meeting time per account, one meeting at a time.
MONTHLY_MINUTES = 1800
LIVE_MEETING_IDLE_S = 15 * 60     # a meeting that took a token this recently is still "in progress"
MEETING_MAX_MINUTES = 480         # a meeting left open counts at most this long
MEETING_STALE_S = 3 * 3600        # a live meeting quiet this long was left open: it ends

# Search (02 7.2)
WHOLE_CONTEXT_TOKENS = 6000       # knowledge this small goes into every answer whole
SEARCH_PAGES = 4
CHARS_PER_TOKEN = 2.0             # rough Korean estimate for the rule above

# Detection (02 5.2, 6.1)
MIN_SENTENCE_CHARS = 4
SHOWN_MATCH = 0.6                 # n-gram containment that marks a turn as read off the screen
SHOWN_WINDOW_S = 120
SEARCH_FLOOR = 1.0                # BM25 score a "~요" sentence needs to be a question candidate
ANSWERS_PER_MINUTE = 12           # breakage guard, not a cost control
GOAL_MATCH = 0.6                  # containment that marks a turn as the seller asking a goal question (G)
DECK_OVERLAP = 0.25               # share of a turn's trigrams found in the deck, with 저희 제품… (D)
DECK_OVERLAP_ALONE = 0.35         # … or this much without it. 11-06 실측(TTS 역할극 1회): 판매자 설명 0.36-0.67, 고객 질문 ≤0.30, 고객의 다른 말 0.00
NEAR_VOICE = False                # N: louder cluster of the meeting's turns; on only if S0 T2 says the RMS splits
NEAR_VOICE_MIN_TURNS = 10

# Goal tracking (02 5.4, 6.3)
TRACK_EVERY_S = 45.0              # a call at most this long after the last, when there is new talk
TRACK_LULL_S = 8.0                # … or this long after the last sentence (an answer ended, the room went quiet)
TRACK_MIN_GAP_S = 10.0
TRACKS_PER_HOUR = 80
TRACK_OVERLAP_S = 60.0            # earlier talk sent again with the new turns
SUMMARY_CHARS = 40
ECHO_WINDOW_S = 120.0             # a number the seller said this recently, repeated, is no answer
MIN_GOALS, MAX_GOALS = 1, 7

# Next question (01 기능 4)
SUGGEST_REPEAT_S = 180.0
EMPHASIS_BEFORE_END_S = 600.0

# Cards (01 2.2, F10)
CARD_DEADLINE_S = 8.0
ANSWER_CHARS = 70                 # two answer lines together
FOLLOW_UP_CHARS = 35

# Translation (02 5.3)
TRANSLATE_CONTEXT_TURNS = 2
TRANSLATE_TIMEOUT_S = 8.0
