"""The lexicon port and its in-memory implementation ([R30.55]).

A lexicon answers which character or word a set of tiles forms. Component tiles are
unordered (a multiset), character tiles are ordered, because 光明 is a word and 明光
is not. Equivalence groups let variant forms of one component (亻 and 人) match each
other without the pack listing every spelling.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from contexts.activities.domain.game.errors import LexiconInvalid
from contexts.activities.domain.game.model import MAX_SET_SIZE, TileUnit


@dataclass(frozen=True, slots=True)
class LexiconEntry:
    """A target and the tiles that build it, in display form."""

    text: str
    parts: tuple[str, ...]


class Lexicon(Protocol):
    @property
    def version(self) -> str: ...

    def canonical(self, value: str) -> str:
        """The representative of ``value``'s equivalence group, or ``value`` itself."""
        ...

    def forms(self, unit: TileUnit, values: Sequence[str]) -> tuple[str, ...]:
        """Every target these tile values form; empty when the set is not accepted."""
        ...

    def entries(self, unit: TileUnit) -> Sequence[LexiconEntry]: ...


class PackLexicon:
    """A lexicon built from already-parsed pack data.

    Entries are validated here and not only in the file loader, so any other source
    (a test, a later database-backed pack) gets the same guarantees.
    """

    def __init__(
        self,
        *,
        version: str,
        entries: Mapping[TileUnit, Iterable[LexiconEntry]],
        equivalents: Iterable[Sequence[str]] = (),
    ) -> None:
        if not version.strip():
            raise LexiconInvalid("a lexicon needs a version")
        self._version = version
        self._canon = _build_canon(equivalents)
        self._entries: dict[TileUnit, tuple[LexiconEntry, ...]] = {}
        self._index: dict[TileUnit, dict[tuple[str, ...], tuple[str, ...]]] = {}
        for unit in TileUnit:
            checked = tuple(_check_entry(entry) for entry in entries.get(unit, ()))
            self._entries[unit] = tuple(sorted(checked, key=lambda e: (e.text, e.parts)))
            self._index[unit] = self._build_index(unit, self._entries[unit])

    @property
    def version(self) -> str:
        return self._version

    def canonical(self, value: str) -> str:
        return self._canon.get(value, value)

    def forms(self, unit: TileUnit, values: Sequence[str]) -> tuple[str, ...]:
        return self._index[unit].get(self._key(unit, values), ())

    def entries(self, unit: TileUnit) -> Sequence[LexiconEntry]:
        return self._entries[unit]

    def _key(self, unit: TileUnit, values: Sequence[str]) -> tuple[str, ...]:
        canon = tuple(self.canonical(v) for v in values)
        return tuple(sorted(canon)) if unit is TileUnit.COMPONENT else canon

    def _build_index(
        self, unit: TileUnit, entries: Sequence[LexiconEntry]
    ) -> dict[tuple[str, ...], tuple[str, ...]]:
        grouped: dict[tuple[str, ...], list[str]] = {}
        for entry in entries:
            texts = grouped.setdefault(self._key(unit, entry.parts), [])
            if entry.text not in texts:
                texts.append(entry.text)
        return {key: tuple(texts) for key, texts in grouped.items()}


def _build_canon(equivalents: Iterable[Sequence[str]]) -> dict[str, str]:
    canon: dict[str, str] = {}
    for group in equivalents:
        members = list(group)
        if len(members) < 2 or any(not m for m in members):
            raise LexiconInvalid("an equivalence group needs at least two non-empty values")
        for member in members:
            if member in canon:
                raise LexiconInvalid(f"{member!r} is in more than one equivalence group")
            canon[member] = members[0]
    return canon


def _check_entry(entry: LexiconEntry) -> LexiconEntry:
    if not entry.text.strip():
        raise LexiconInvalid("a lexicon entry needs text")
    if not 2 <= len(entry.parts) <= MAX_SET_SIZE:
        raise LexiconInvalid(f"{entry.text!r} must have 2 to {MAX_SET_SIZE} parts")
    if any(not part.strip() for part in entry.parts):
        raise LexiconInvalid(f"{entry.text!r} has an empty part")
    return entry
