"""Every tunable number in one place. Product values are hypotheses (docs/01-product.md);
change them here, not in the modules that use them."""

import os
from pathlib import Path

DATA_DIR = Path(os.environ.get("CUEVY_DATA", Path(__file__).resolve().parent.parent / "data"))
WEB_DIR = Path(__file__).resolve().parent.parent / "web"

# Sign-in. S1 uses fixed development tokens ("token=account" pairs, comma separated);
# Google sign-in replaces this in S4.
DEV_TOKENS = dict(pair.split("=", 1) for pair in os.environ.get("CUEVY_DEV_TOKENS", "").split(",") if "=" in pair)
SESSION_COOKIE = "cuevy_session"
SESSION_DAYS = 30

# Models (02 8.1). The API key lives on the server only.
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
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

# Cards (01 2.2, F10)
CARD_DEADLINE_S = 8.0
# Without the page's clock offset the network time is unknown; this much is assumed for it.
UNMEASURED_NETWORK_S = 1.0
ANSWER_CHARS = 70                 # two answer lines together
FOLLOW_UP_CHARS = 35

# Translation (02 5.3)
TRANSLATE_CONTEXT_TURNS = 2
TRANSLATE_TIMEOUT_S = 8.0
