"""Tokenising helpers shared by the lexical index, the query step and the checks."""

from __future__ import annotations

import re

STOPWORDS = frozenset(
    """a an and are as at be been but by can could did do does for from had has have how i if in into is it
    its me my of on or our should so than that the their them then there these they this to was we were
    what when where which who why will with would you your not no any all also may might must shall
    about after before over under up down out off again more most some such only own same too very
    just""".split()
)

_WORD = re.compile(r"[A-Za-z0-9]+")
_CAMEL = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|[0-9]+")


def words(text: str) -> list[str]:
    """Lower-cased alphanumeric tokens, in order."""
    return [w.lower() for w in _WORD.findall(text)]


def content_words(text: str) -> list[str]:
    """Tokens that carry meaning: stopwords and single characters removed."""
    return [w for w in words(text) if len(w) > 1 and w not in STOPWORDS]


def split_camel(name: str) -> str:
    """`KubePodCrashLooping` -> `Kube Pod Crash Looping`; `etcdNoLeader` -> `etcd No Leader`."""
    return " ".join(_CAMEL.findall(name.replace("_", " ").replace("-", " ")))


def stem(word: str) -> str:
    """A crude suffix stripper, used only by the support check (not by the index)."""
    for suffix in ("ing", "ed", "es", "s"):
        if len(word) > len(suffix) + 3 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word
