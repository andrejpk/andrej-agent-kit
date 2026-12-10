"""Flag narration phrasing that sounds machine-written or that the voice paces badly.

The contrast and staging rules follow patterns from Wikipedia's "Signs of AI writing"
guide, as catalogued by the MIT-licensed Humanizer skill (github.com/blader/humanizer).
They are a cheap first pass: a match is a prompt to reread the sentence, not an error.
"""

from __future__ import annotations

import re

from azure_narration import APOSTROPHES, DEFAULT_PAUSES, spoken_parts, tokens

MAX_RUN_WORDS = 28
_AUX_NEGATION = r"\b(?:is|are|was|were|does|do|did)(?:n't|\s+not)\b"
# A negation inside a condition ("If the job isn't ready, it is retried") is not a contrast.
_SUBORDINATE = re.compile(
    r"(?i)^(?:if|when|whenever|unless|because|although|though|while|since|until|once|after|before)\b"
)
_CONTRAST = re.compile(
    r"(?i)(?:\b\w+(?:'s|'re)\s+not|" + _AUX_NEGATION + r")[^.?!]{0,60}[,;:]\s*"
    r"(?:it|they|this|that)(?:'s|'re|\s+is|\s+are|\s+was|\s+were)\b"
)

STYLE_RULES = [
    (r"(?i)(?:\bnot|n't)\s+(?:just|only|merely|simply)\b(?![^.?!]*\bbut\s+also\b)",
     "'not just X' framing; state the point directly"),
    (r",\s+not\s+(?!only\b|just\b|merely\b|simply\b)[^,.;?!]{1,60}(?=[.?!;,])",
     "'X, not Y' contrast; drop the foil unless it corrects a real misconception"),
    (r"(?i)\bnot\s+(?:a|an|the)\s+[^,.;?!]{1,40},\s*but\s+(?:a|an|the)\b",
     "'not X, but Y' contrast; state Y directly"),
    (r"\b[Nn]ot [^.,;]{1,30}[,.] [Nn]ot [^.,;]{1,30}[.,]", "'not X, not Y' list"),
    (r"(?:^|(?<=[.?!]\s))Instead of\b|,\s+instead of\b", "'instead of' contrast; consider stating only the claim"),
    (r"(?i),\s+(?:even\s+)?(?:when|if|though)\s+\w+(?:'re|'s|\s+are|\s+is)\s+not[.?!]", "tailing negation"),
    (r"(?:^|(?<=[.?!]\s))(Not|No|Just|For|Only|Never|Every)\b[^.?!,]{0,30}\.\s+\1\b[^.?!,]{0,30}\.",
     "repeated dramatic fragments; merge into one sentence"),
    (r"(?i)\b(?:here's (?:the thing|the catch|the kicker|the key|why|what)|let's (?:dive|unpack|break it down)"
     r"|the (?:hard|real|key|tricky) (?:part|question|truth) is|the bottom line|make no mistake"
     r"|let that sink in|at its core|the truth is)\b",
     "staged run-up; start with the point"),
    (r"(?i)\b(?:delve|tapestry|testament|landscape|pivotal|seamless(?:ly)?|game.changer|cutting.edge"
     r"|transformative|paradigm|synergy|holistic|realm|foster|underscore|showcas\w+|vibrant"
     r"|more than ever|in today's|ever.evolving)\b",
     "inflated wording; use a plain word or a concrete fact"),
    (r"(?i)\b(?:serves|stands) as\b|\bboasts\b", "'serves as' / 'boasts'; prefer 'is' / 'has'"),
    (r"[\u2014\u2013]", "dash; the voice reads it as a hard stop or skips it, so use a comma or [0.3]"),
]


def _sentences(text: str) -> list[str]:
    text = re.sub(r"\s*\[\d+(?:\.\d+)?\]\s*", " ", APOSTROPHES.sub("'", text)).strip()
    return [sentence for sentence in re.split(r"(?<=[.?!])\s+", text) if sentence]


def _speech_runs(text: str, pauses: dict[str, float]) -> list[str]:
    """Stretches spoken without a sentence end or pause, split exactly as synthesis splits them."""
    return [run for part in spoken_parts(text, pauses) if isinstance(part, str)
            for run in re.split(r"(?<=[.?!])\s+", part) if run]


def lint_narration(segments: dict[str, str], pauses: dict[str, float] | None = None) -> list[str]:
    """Return one note per suspicious phrase, as "<segment>: <rule>: "<quote>"."""
    pauses = DEFAULT_PAUSES if pauses is None else pauses
    notes = []
    for key, text in segments.items():
        sentences = _sentences(text)
        spoken = " ".join(sentences)
        for sentence in sentences:
            match = _CONTRAST.search(sentence)
            if match and not _SUBORDINATE.match(sentence):
                notes.append(f"{key}: 'it isn't X, it's Y' contrast; state Y directly: \"{match.group(0)}\"")
        for pattern, label in STYLE_RULES:
            for match in re.finditer(pattern, spoken):
                notes.append(f"{key}: {label}: \"{match.group(0).strip()}\"")
        for first, second in zip(sentences, sentences[1:]):
            if re.search(_AUX_NEGATION, first, re.I) and not _SUBORDINATE.match(first) and (
                re.match(r"(?:It|They)(?:'s|'re|\s+is|\s+are|\s+means)\b", second)
                or re.fullmatch(r"[A-Z]\w*(?:\s+\w+){0,4}\s+(?:is|are)\.", second)
            ):
                notes.append(f"{key}: 'X isn't A. It's B' contrast; state B directly: \"{first} {second}\"")
        for run in _speech_runs(text, pauses):
            if (count := len(tokens(run))) > MAX_RUN_WORDS:
                notes.append(f"{key}: {count} words without a pause; split the sentence or add a [0.3] pause")
    return notes
