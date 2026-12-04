"""SubRip (.srt) captions from narration text and word timings, independent of Manim."""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from azure_narration import PAUSE_TOKEN, tokens as spoken_tokens

MAX_LINE = 42
MAX_LINES = 2
MIN_SECONDS = 1.0
MAX_SECONDS = 7.0
GAP = 0.05
LINGER = 0.3
SILENCE_SPLIT = 0.8
SECONDS_PER_CHAR = 0.07

AFFIXES = re.compile(r"^([(\[\"'\u201c\u2018]*)(.*?)([)\]\"'\u201d\u2019.,;:!?\u2026]*)$", re.DOTALL)
SENTENCE_END = re.compile(r"[.!?\u2026][)\]\"'\u201d\u2019]*$")
CLAUSE_END = re.compile(r"[,;:\u2014\u2013][)\]\"'\u201d\u2019]*$|\s[\u2014\u2013-]$")
WEAK = {"a", "an", "the", "to", "of", "and", "or", "but", "in", "on", "for", "with", "by", "at", "from", "that", "is"}


@dataclass
class Unit:
    text: str
    start: float = 0.0
    end: float = 0.0
    timed: bool = False


@dataclass
class Cue:
    start: float
    end: float
    lines: list[str]


def phrases(text: str) -> list[str]:
    """Narration text between [n] pauses; the pause markup itself is never shown."""
    return PAUSE_TOKEN.split(text)[::2]


def tokens(text: str) -> list[str]:
    """Displayed words of one phrase; symbol-only tokens such as "<" or "-" join a neighbor."""
    out: list[str] = []
    for raw in text.split():
        if out and (not spoken_tokens(raw) or not spoken_tokens(out[-1])):
            out[-1] += " " + raw
        else:
            out.append(raw)
    return out


def word_spans(words: list[list], seconds: float) -> list[tuple[float, float]]:
    """(start, end) of each timed word; ends are estimated from length and never pass the next start."""
    spans = []
    for index, (word, start) in enumerate(words):
        start = float(start)
        limit = float(words[index + 1][1]) if index + 1 < len(words) else seconds
        spans.append((start, max(start, min(limit, start + 0.15 + SECONDS_PER_CHAR * len(str(word))))))
    return spans


def _share(count: int, first: int, end: int) -> list[tuple[int, int]]:
    """Split word indexes [first, end) into count in-order ranges (first, last); empty when none are left."""
    size = end - first
    if size <= 0:
        return [(-1, -1)] * count
    return [(first + k * size // count, max(first + k * size // count, first + (k + 1) * size // count - 1))
            for k in range(count)]


def align(units: list[list[Unit]], words: list[list], seconds: float) -> None:
    """Time each displayed unit, grouped by pause-separated phrase, from the timed spoken words.

    Units take the full span of the words they match. Source text spoken differently (30% as
    "thirty percent") takes the words between its matched neighbors, split at the largest silences
    when the span crosses a pause. Unmatched units snap to a neighbor in the same phrase."""
    expected, owner, phrase_of = [], [], []
    for p, phrase in enumerate(units):
        for unit in phrase:
            for token in spoken_tokens(unit.text):
                expected.append(token)
                owner.append(unit)
                phrase_of.append(p)
    spoken = ["".join(spoken_tokens(str(w))) for w, _ in words]
    spans = word_spans(words, seconds)
    hits: dict[int, tuple[int, int]] = {}
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, expected, spoken, autojunk=False).get_opcodes():
        if tag == "equal":
            hits.update((i1 + k, (j1 + k, j1 + k)) for k in range(i2 - i1))
        elif tag == "replace":
            runs = [[i1]]
            for i in range(i1 + 1, i2):
                if phrase_of[i] == phrase_of[runs[-1][0]]:
                    runs[-1].append(i)
                else:
                    runs.append([i])
            cuts = sorted(range(j1 + 1, j2), key=lambda j: spans[j - 1][1] - spans[j][0])[:len(runs) - 1]
            bounds = [j1, *sorted(cuts)] + [j2] * (len(runs) - len(cuts))
            for run, first, end in zip(runs, bounds, bounds[1:]):
                hits.update((i, r) for i, r in zip(run, _share(len(run), first, end)) if r[0] >= 0)
    for i, (first, last) in sorted(hits.items()):
        unit = owner[i]
        if not unit.timed:
            unit.start, unit.timed = spans[first][0], True
        unit.end = max(unit.end, spans[last][1])
    latest = 0.0
    for phrase in units:
        timed = [u for u in phrase if u.timed]
        anchor = timed[0].start if timed else latest
        for unit in phrase:
            if unit.timed:
                anchor = unit.end
            else:
                unit.start = unit.end = anchor
            unit.start = max(unit.start, latest)
            unit.end = max(unit.end, unit.start)
            latest = unit.start


def _parts(token: str) -> tuple[str, str, str]:
    lead, core, trail = AFFIXES.match(token).groups()
    return lead, core, trail


def _joined(window: list[Unit], text: str) -> Unit:
    return Unit(text, window[0].start, max(u.end for u in window), any(u.timed for u in window))


def substitute(units: list[Unit], replacements: dict[str, str]) -> list[Unit]:
    """Apply exact caption replacements, then collapse spelled-out letters such as "A P I" to "API".
    The result spans every word it replaces."""
    rules = sorted(((key.split(), value) for key, value in replacements.items()), key=lambda r: -len(r[0]))
    out: list[Unit] = []
    i = 0
    while i < len(units):
        for keys, value in rules:
            window = units[i:i + len(keys)]
            if len(window) < len(keys):
                continue
            parts = [_parts(u.text) for u in window]
            if all(p[1] == k for p, k in zip(parts, keys)) and not any(
                p[2] for p in parts[:-1]) and not any(p[0] for p in parts[1:]):
                out.append(_joined(window, parts[0][0] + value + parts[-1][2]))
                i += len(keys)
                break
        else:
            j = i
            while j < len(units) and re.fullmatch(r"[A-Z]", _parts(units[j].text)[1]) and (
                j == i or not _parts(units[j].text)[0]) and (j == i or not _parts(units[j - 1].text)[2]):
                j += 1
            if j - i >= 2:
                parts = [_parts(u.text) for u in units[i:j]]
                out.append(_joined(units[i:j], parts[0][0] + "".join(p[1] for p in parts) + parts[-1][2]))
                i = j
            else:
                out.append(units[i])
                i += 1
    return out


def hard_wrap(units: list[Unit]) -> list[Unit]:
    """Break any single unit longer than a caption line into line-sized pieces sharing its time span."""
    out = []
    for unit in units:
        if len(unit.text) <= MAX_LINE:
            out.append(unit)
            continue
        pieces = [unit.text[k:k + MAX_LINE] for k in range(0, len(unit.text), MAX_LINE)]
        step = (unit.end - unit.start) / len(pieces)
        out += [Unit(piece, unit.start + k * step, unit.start + (k + 1) * step, unit.timed)
                for k, piece in enumerate(pieces)]
    return out


def wrap(text: str) -> list[str] | None:
    """Two balanced lines of at most MAX_LINE characters, or None when the text does not fit."""
    if len(text) <= MAX_LINE:
        return [text]
    best = None
    for match in re.finditer(" ", text):
        top, bottom = text[:match.start()], text[match.end():]
        if len(top) > MAX_LINE or len(bottom) > MAX_LINE:
            continue
        score = abs(len(top) - len(bottom))
        if re.search(r"[,.;:!?]$", top):
            score -= 8
        if top.rsplit(" ", 1)[-1].lower() in WEAK:
            score += 6
        if best is None or score < best[0]:
            best = (score, [top, bottom])
    return best[1] if best else None


def _text(units: list[Unit]) -> str:
    return " ".join(u.text for u in units)


def _fits(units: list[Unit]) -> bool:
    return wrap(_text(units)) is not None and units[-1].end - units[0].start <= MAX_SECONDS


def _split(units: list[Unit]) -> list[list[Unit]]:
    if len(units) == 1 or _fits(units):
        return [units]
    total = len(_text(units))
    best = None
    for k in range(1, len(units)):
        left, right = units[:k], units[k:]
        score = 2 * abs(len(_text(left)) - len(_text(right))) / total
        if CLAUSE_END.search(left[-1].text):
            score -= 1
        if right[0].start - left[-1].end >= 0.25:
            score -= 0.8
        if _parts(left[-1].text)[1].lower() in WEAK:
            score += 0.5
        if best is None or score < best[0]:
            best = (score, k)
    return _split(units[:best[1]]) + _split(units[best[1]:])


def _groups(block: list[Unit]) -> list[list[Unit]]:
    """Caption-sized groups of one block, merging short neighbors that still fit together."""
    sentences, current = [], []
    for unit in block:
        current.append(unit)
        if SENTENCE_END.search(unit.text):
            sentences.append(current)
            current = []
    if current:
        sentences.append(current)
    groups = [piece for sentence in sentences for piece in _split(sentence)]
    merged = [groups[0]]
    for group in groups[1:]:
        short = min(g[-1].end - g[0].start for g in (merged[-1], group)) < MIN_SECONDS * 1.2
        if short and _fits(merged[-1] + group):
            merged[-1] = merged[-1] + group
        else:
            merged.append(group)
    return merged


def segment_cues(text: str, words: list[list], seconds: float, start: float,
                 replacements: dict[str, str] | None = None) -> list[Cue]:
    """Cues for one narration clip that starts at `start` seconds in the final video.
    Pauses and measured silences of SILENCE_SPLIT seconds or more always end a cue."""
    units = [[Unit(t) for t in tokens(phrase)] for phrase in phrases(text)]
    units = [phrase for phrase in units if phrase]
    if not units:
        return []
    align(units, words, seconds)
    blocks = []
    for phrase in units:
        current: list[Unit] = []
        for unit in hard_wrap(substitute(phrase, replacements or {})):
            if current and unit.start - current[-1].end >= SILENCE_SPLIT:
                blocks.append(current)
                current = []
            current.append(unit)
        blocks.append(current)
    return [
        Cue(start + g[0].start, start + g[-1].end + LINGER, wrap(_text(g)) or [_text(g)])
        for block in blocks for g in _groups(block)
    ]


def finalize(cues: list[Cue], duration: float) -> list[Cue]:
    """Order cues in whole milliseconds: distinct starts, MIN_SECONDS to MAX_SECONDS on screen unless
    the next cue or the end of the video comes first, GAP between cues, nothing after `duration`."""
    cues = sorted(cues, key=lambda c: c.start)
    limit, gap, step = round(duration * 1000), round(GAP * 1000), 2 * round(GAP * 1000)
    starts: list[int] = []
    for cue in cues:
        begin = round(cue.start * 1000)
        if starts:
            begin = max(begin, starts[-1] + step)
        if begin >= limit:
            break
        starts.append(begin)
    out = []
    for index, begin in enumerate(starts):
        cue = cues[index]
        end = min(max(round(cue.end * 1000), begin + round(MIN_SECONDS * 1000)),
                  begin + round(MAX_SECONDS * 1000), limit)
        if index + 1 < len(starts):
            end = min(end, starts[index + 1] - gap)
        out.append(Cue(begin / 1000, max(end, begin + 1) / 1000, cue.lines))
    return out


def timestamp(seconds: float) -> str:
    ms = max(0, round(seconds * 1000))
    return f"{ms // 3_600_000:02d}:{ms // 60_000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def to_srt(cues: list[Cue]) -> str:
    return "\n".join(
        f"{n}\n{timestamp(c.start)} --> {timestamp(c.end)}\n" + "\n".join(c.lines) + "\n"
        for n, c in enumerate(cues, 1)
    )
