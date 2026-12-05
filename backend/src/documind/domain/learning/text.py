"""Small text helpers for memories: normalization, similarity, sentence splitting."""

from __future__ import annotations

import re

_WORD = re.compile(r"[a-z0-9][a-z0-9+#.\-]*", re.IGNORECASE)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[\"'(A-Z0-9])|\n+")
STOPWORDS = frozenset(
    [
        "a",
        "an",
        "the",
        "and",
        "or",
        "but",
        "if",
        "then",
        "so",
        "of",
        "to",
        "in",
        "on",
        "at",
        "for",
        "with",
        "by",
        "from",
        "as",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "am",
        "do",
        "does",
        "did",
        "have",
        "has",
        "had",
        "i",
        "me",
        "my",
        "mine",
        "myself",
        "you",
        "your",
        "yours",
        "we",
        "us",
        "our",
        "ours",
        "they",
        "them",
        "their",
        "it",
        "its",
        "this",
        "that",
        "these",
        "those",
        "there",
        "here",
        "what",
        "which",
        "who",
        "whom",
        "when",
        "where",
        "why",
        "how",
        "not",
        "no",
        "yes",
        "very",
        "really",
        "just",
        "also",
        "too",
        "than",
        "into",
        "over",
        "about",
        "after",
        "before",
        "up",
        "down",
        "out",
        "can",
        "could",
        "should",
        "would",
        "will",
        "shall",
        "may",
        "might",
        "must",
        "please",
        "always",
        "usually",
        "generally",
        "now",
        "more",
        "most",
        "less",
        "some",
        "any",
        "all",
        "each",
        "every",
        "such",
        "own",
        "same",
        "other",
    ]
)


def sentences(text: str) -> list[str]:
    """Split on sentence ends without breaking names such as ``Next.js`` or ``.NET``."""
    parts = _SENTENCE_END.split(text.strip())
    return [p.strip() for p in parts if p and p.strip()]


def tokens(text: str) -> set[str]:
    out: set[str] = set()
    for raw in _WORD.findall(text.casefold()):
        word = raw.strip(".-")
        if not word or word in STOPWORDS:
            continue
        if len(word) > 4 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]  # crude plural folding: "answers" ~ "answer"
        out.add(word)
    return out


def normalize(text: str) -> str:
    """A stable form for exact-duplicate checks: case, punctuation and spacing folded."""
    return " ".join(re.sub(r"[^\w\s+#.]", " ", text.casefold()).split()).strip(" .")


def similarity(a: str, b: str) -> float:
    """Jaccard similarity of content words (0..1)."""
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


_SWAPS: tuple[tuple[str, str], ...] = (
    (r"\bI am\b", "you are"),
    (r"\bI was\b", "you were"),
    (r"\bI'm\b", "you're"),
    (r"\bI've\b", "you've"),
    (r"\bI'd\b", "you'd"),
    (r"\bI'll\b", "you'll"),
    (r"\bwe are\b", "you are"),
    (r"\bwe're\b", "you're"),
    (r"\bwe've\b", "you've"),
    (r"\bwe'll\b", "you'll"),
    (r"\bmyself\b", "yourself"),
    (r"\bourselves\b", "yourselves"),
    (r"\bmine\b", "yours"),
    (r"\bours\b", "yours"),
    (r"\bmy\b", "your"),
    (r"\bour\b", "your"),
    (r"\bme\b", "you"),
    (r"\bus\b", "you"),
    (r"\bI\b", "you"),
    (r"\bwe\b", "you"),
)
_LEAD_INS = re.compile(
    r"^(?:(?:please\s+)?(?:remember|note|keep in mind)(?:\s+that)?[:,]?\s+|"
    r"(?:recently|lately|nowadays|these days|actually|also|by the way|btw|fyi|"
    r"for (?:the )?future reference|from now on|going forward)[,:]?\s+)",
    re.IGNORECASE,
)


def strip_lead_in(text: str) -> str:
    previous = None
    out = text.strip()
    while previous != out:
        previous = out
        out = _LEAD_INS.sub("", out).strip()
    return out


_US = re.compile(r"\bUS\b")
_US_PLACEHOLDER = "\x00\x01\x00"  # no word characters, so no pronoun rule can match it


def _protect(text: str) -> str:
    """ "US" (the country) is not the pronoun "us"."""
    return _US.sub(_US_PLACEHOLDER, text)


def _restore(text: str) -> str:
    return text.replace(_US_PLACEHOLDER, "US")


def second_person(text: str) -> str:
    """Rewrite a first-person statement as addressed to its author.

    "I prefer concise answers." -> "You prefer concise answers."
    "Our procurement process requires…" -> "Your procurement process requires…"
    """
    out = _protect(text.strip())
    for pattern, repl in _SWAPS:
        out = re.sub(pattern, repl, out, flags=re.IGNORECASE if pattern[2:3] != "I" else 0)
    out = re.sub(
        r"\byou (prefers|likes|wants|uses|works|needs)\b", lambda m: "you " + m.group(1)[:-1], out
    )
    out = _restore(out)
    out = out[:1].upper() + out[1:]
    if out and out[-1] not in ".!?":
        out += "."
    return out


# --------------------------------------------------------------------------- agent form

_IRREGULAR = {"have": "has", "do": "does", "go": "goes", "am": "is", "are": "is", "were": "was"}
_PAST = frozenset(
    [
        "was",
        "were",
        "had",
        "did",
        "made",
        "went",
        "chose",
        "agreed",
        "set",
        "put",
        "kept",
        "took",
        "gave",
        "got",
        "became",
        "began",
        "moved",
        "switched",
    ]
)
_ADVERB = r"(?:(?:primarily|mainly|mostly|usually|generally|really|always|often|currently|now|also|"
_ADVERB += r"still|typically|normally|recently|strongly|definitely|actually|only|just)\s+)?"


def _third_person_verb(verb: str) -> str:
    lower = verb.casefold()
    if lower in _IRREGULAR:
        return _IRREGULAR[lower]
    if lower in {"can", "could", "will", "would", "should", "may", "might", "must", "shall"}:
        return verb
    if lower.endswith("s") and not lower.endswith("ss"):
        return verb
    if lower.endswith("ed") or lower in _PAST:
        return verb  # past tense is the same for every subject
    if re.search(r"(?:ch|sh|x|ss|z|o)$", lower):
        return verb + "es"
    if re.search(r"[^aeiou]y$", lower):
        return verb[:-1] + "ies"
    return verb + "s"


def agent_statement(text: str, *, workspace: bool) -> str:
    """Rewrite a first-person statement as a self-contained fact for the assistant.

    Personal: "I primarily work with React." -> "The user primarily works with React."
    Workspace: "Our procurement process requires finance review." ->
    "The organization's procurement process requires finance review."

    Written in the third person on purpose: the model reads it as information about
    someone, never as an instruction addressed to itself.
    """
    out = _protect(text.strip())
    subject = "the organization" if workspace else "the user"
    possessive = "the organization's" if workspace else "the user's"
    # Subject pronoun + verb: conjugate the verb for a third-person subject.
    pronoun = r"\bwe\b" if workspace else r"\bI\b"
    flags = re.IGNORECASE if workspace else 0
    out = re.sub(
        pronoun + r"\s+(" + _ADVERB + r")([a-zA-Z]+)",
        lambda m: f"{subject} {m.group(1)}{_third_person_verb(m.group(2))}",
        out,
        flags=flags,
    )
    swaps = (
        (
            (r"\bwe're\b", f"{subject} is"),
            (r"\bwe've\b", f"{subject} has"),
            (r"\bours\b", possessive),
            (r"\bour\b", possessive),
            (r"\bus\b", subject),
            (r"\bwe\b", subject),
            (r"\bourselves\b", "itself"),
        )
        if workspace
        else (
            (r"\bI'm\b", f"{subject} is"),
            (r"\bI've\b", f"{subject} has"),
            (r"\bI'd\b", f"{subject} would"),
            (r"\bI'll\b", f"{subject} will"),
            (r"\bmine\b", possessive),
            (r"\bmy\b", possessive),
            (r"\bme\b", subject),
            (r"\bmyself\b", "themselves"),
            (r"\bI\b", subject),
        )
    )
    for pattern, repl in swaps:
        out = re.sub(pattern, repl, out, flags=re.IGNORECASE if pattern[2:3] != "I" else 0)
    if workspace:
        # A second mention of the organization reads better as "its".
        first = out.casefold().find("the organization")
        if first != -1:
            head, tail = out[: first + 16], out[first + 16 :]
            tail = re.sub(r"\bthe organization's\b", "its", tail)
            out = head + tail
    out = _restore(out)
    out = out[:1].upper() + out[1:]
    if out and out[-1] not in ".!?":
        out += "."
    return out
