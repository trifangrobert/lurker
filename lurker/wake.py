"""Finds "hey lurker" in a transcript, allowing for how speech to text mangles it."""
import re
import unicodedata

_NAME = r"l[auoe]r[ck]h?[aeiou]?r(?![^\W\d_])[\s,.!?:-]*"
_OPENS = re.compile(rf"^\W*(?:[^\W\d_]{{1,4}}[\s,.!?]+)?{_NAME}", re.I)  # "lurker ...", "A Lurker. ..."
# Matched without diacritics, and anywhere in the sentence: "... so hey lurker, ..."
_GREETING = r"hey|hei|ei|hay|heya|hi|yo|hello|helo|hallo|halo|alo|allo|ok|okay|salut|servus|buna"
_HEY = re.compile(rf"\b(?:{_GREETING})\b[\s,.!?]*{_NAME}", re.I)
_STOP = re.compile(r"^(?:stop|stai|gata|taci|oprește-te|opreste-te|shut up|be quiet|cancel)\b[\s.!]*(?:it|now|please|lurker)?[\s.!]*$", re.I)


def parse_wake(text: str) -> str | None:
    """What was said after the name, "" if only the name was said, or None if lurker wasn't addressed."""
    text = unicodedata.normalize("NFC", re.sub(r"h-e-[yi]", "hey", text, flags=re.I)).strip()
    # same length as text, so positions match
    plain = "".join(unicodedata.normalize("NFD", c)[0] for c in text)
    m = _OPENS.search(plain) or _HEY.search(plain)
    return text[m.end():].strip() if m else None


def is_stop(text: str) -> bool:
    return bool(_STOP.match(text.strip()))
