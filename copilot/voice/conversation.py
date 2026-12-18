"""Step 8.10-8.11: sleep phrases and the "was that meant for me?" filter used in conversation mode."""
from __future__ import annotations

import re

from rapidfuzz import fuzz

SHORT_OK = {"yes", "no", "yeah", "yep", "nope", "stop", "cancel", "okay", "ok", "sure", "thanks", "wait", "pause",
            "continue", "next", "back", "undo", "haan", "avunu", "ledu", "vaddu"}


def _norm(text: str) -> str:
    return " ".join(re.findall(r"[\w']+", text.casefold()))


def is_sleep_phrase(text: str, phrases: list[str]) -> bool:
    """True for "go to sleep", "that's all", "bye Veda" ... but not for real commands that contain them."""
    t = _norm(text)
    if not t or len(t.split()) > 6:
        return False
    return any(fuzz.ratio(t, _norm(p)) >= 85 for p in phrases)


def worth_sending(text: str, no_speech_prob: float, min_words: int, no_speech_max: float) -> bool:
    """While awake: drop likely noise, other people's half sentences and very short fragments."""
    t = _norm(text)
    if not t:
        return False
    if no_speech_prob > no_speech_max:
        return False
    words = t.split()
    return len(words) >= min_words or (len(words) == 1 and words[0] in SHORT_OK)
