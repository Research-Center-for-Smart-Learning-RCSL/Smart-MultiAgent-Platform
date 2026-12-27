"""Pure conversion of the research tables into lexicon packs.

Reading files and writing the pack live in ``__main__``; everything here takes rows
and returns a pack dict, so the rules (which words and which equivalences are kept)
can be tested without touching a disk.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Collection, Iterable, Mapping

PAIR_TEXT = "答案字"
PAIR_PART_A = "部件A(左或上)"
PAIR_PART_B = "部件B(右或下)"
PAIR_STRUCTURE = "結構"
PAIR_IDS = "IDS(台灣字形優先)"

# The pair table names each character's structure twice, in words and as the operator
# that opens its IDS; a row where they disagree is an error in the table, not a choice.
STRUCTURES = {"左右": ("lr", "⿰"), "上下": ("tb", "⿱")}

VARIANT_TYPE = "組別類型"
VARIANT_GROUP = "組名"
VARIANT_PART = "部件"

DEFAULT_EQUIVALENCE_TYPES = frozenset({"同一性變體"})

# The ministry dictionary marks a proper noun by the first words of its gloss. The
# research team's T1 generator uses the same pattern, so a word list built here
# agrees with theirs about what counts as a common word.
PROPER_NOUN = re.compile(
    r"^(1\.)?(人名|地名|國名|古國名|書名|篇名|朝代名|姓|星名|山名|河川名|水名|城市名|湖名|島名|縣名|省名|州名)"
)
COMMON_LEVEL = "常用"

# Provisional: wordfreq stands in for the Academia Sinica frequency data, which needs a
# contract the team does not have. 1e-6 keeps about six thousand familiar two-character
# words from a dictionary of twenty-eight thousand.
DEFAULT_MIN_FREQUENCY = 1e-6


class ConversionError(ValueError):
    """The input tables do not have the shape the converter expects."""


def _require(row: Mapping[str, str], column: str) -> str:
    try:
        return row[column].strip()
    except KeyError as exc:
        raise ConversionError(f"missing column {column!r}") from exc


def component_entries(pair_rows: Iterable[Mapping[str, str]]) -> list[dict[str, object]]:
    """One entry per two-component character with its structure, in a stable order.

    The parts stay in the table's order, left or top first, which is the reading order
    a game that judges placement checks ([R30.55]).
    """
    unique: set[tuple[str, str, str, str]] = set()
    for row in pair_rows:
        text = _require(row, PAIR_TEXT)
        part_a, part_b = _require(row, PAIR_PART_A), _require(row, PAIR_PART_B)
        if text and part_a and part_b:
            unique.add((text, part_a, part_b, _structure(row, text)))
    texts = [text for text, *_ in unique]
    if len(texts) != len(set(texts)):
        twice = sorted({t for t in texts if texts.count(t) > 1})
        raise ConversionError(f"characters listed with different components or structures: {twice}")
    return [{"text": text, "parts": [a, b], "structure": s} for text, a, b, s in sorted(unique)]


def _structure(row: Mapping[str, str], text: str) -> str:
    named = _require(row, PAIR_STRUCTURE)
    if named not in STRUCTURES:
        raise ConversionError(f"{text!r} has structure {named!r}, not one of {sorted(STRUCTURES)}")
    code, operator = STRUCTURES[named]
    ids = _require(row, PAIR_IDS)
    if not ids.startswith(operator):
        raise ConversionError(f"{text!r} is {named} but its IDS {ids!r} does not start with {operator}")
    return code


def named_groups(
    variant_rows: Iterable[Mapping[str, str]],
    *,
    types: Collection[str] = DEFAULT_EQUIVALENCE_TYPES,
) -> list[list[str]]:
    """The groups the research table names, as they stand, one list per group name.

    Look-alike groups (a different component that is easy to confuse) are not
    equivalent and are skipped unless a caller names that type on purpose.
    """
    groups: dict[str, list[str]] = {}
    for row in variant_rows:
        if _require(row, VARIANT_TYPE) not in types:
            continue
        part = _require(row, VARIANT_PART)
        name = _require(row, VARIANT_GROUP)
        if part and part not in groups.setdefault(name, []):
            groups[name].append(part)
    return [members for _, members in sorted(groups.items()) if len(members) > 1]


def merge_overlapping(groups: Iterable[list[str]]) -> list[list[str]]:
    """Join groups that share a tile into one.

    A tile can sit in only one equivalence group, and the research table does name one
    glyph in two groups where two radicals are written the same way (the ear 阝 for both
    邑 and 阜). Those are one class here: the cost is that the two radicals become
    interchangeable, which touches the handful of characters that spell either out.
    """
    merged: list[list[str]] = []
    for group in groups:
        overlapping = [m for m in merged if set(m) & set(group)]
        combined = list(group)
        for existing in overlapping:
            merged.remove(existing)
            combined = existing + [tile for tile in combined if tile not in existing]
        merged.append(combined)
    return sorted(merged)


def equivalent_groups(
    variant_rows: Iterable[Mapping[str, str]],
    *,
    types: Collection[str] = DEFAULT_EQUIVALENCE_TYPES,
) -> list[list[str]]:
    """Groups of component tiles that are one component in different glyph forms."""
    return merge_overlapping(named_groups(variant_rows, types=types))


def word_entries(
    dictionary_rows: Iterable[Mapping[str, str]],
    frequency: Mapping[str, float],
    common_chars: Collection[str],
    *,
    min_frequency: float = DEFAULT_MIN_FREQUENCY,
    exclude_words: Collection[str] = frozenset(),
    exclude_chars: Collection[str] = frozenset(),
) -> list[dict[str, object]]:
    """Two-character dictionary words a learner knows: common characters, not a proper
    noun or a spelling variant, frequent enough, and not excluded by the team."""
    words: set[str] = set()
    for row in dictionary_rows:
        word = _require(row, "word")
        if len(word) != 2 or _require(row, "nchar") != "2":
            continue
        if _require(row, "variant_type") or PROPER_NOUN.match(_require(row, "gloss_head")):
            continue
        if not all(char in common_chars for char in word):
            continue
        if word in exclude_words or any(char in exclude_chars for char in word):
            continue
        if frequency.get(word, 0.0) < min_frequency:
            continue
        words.add(word)
    return [{"text": word} for word in sorted(words)]


def common_characters(rows: Iterable[Mapping[str, str]]) -> set[str]:
    """The characters the ministry lists as common, from the research team's table."""
    return {_require(row, "char") for row in rows if _require(row, "level") == COMMON_LEVEL}


def make_pack(
    kind: str,
    *,
    component: list[dict[str, object]] | None = None,
    character: list[dict[str, object]] | None = None,
    equivalents: list[list[str]] | None = None,
) -> dict[str, object]:
    """Assemble a pack whose version names its content, so a replaced pack that holds
    different entries is a different version in every game's record."""
    components = component or []
    body = {
        "equivalents": equivalents or [],
        "component": components,
        "character": character or [],
    }
    digest = hashlib.sha256(
        json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()[:12]
    # Format 2 only when an entry records a structure, so a pack without one keeps the
    # format, and therefore the version, every deal set verified against it names.
    placed = any("structure" in entry for entry in components)
    return {"format": 2 if placed else 1, "version": f"{kind}-{digest}", **body}
