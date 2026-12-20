"""Building a deal that can be played ([R30.51]).

A deck is built by concatenating lexicon entries, so the whole deck partitions into
valid sets by construction. That is necessary for the team to be able to clear the
table and is not sufficient: which player holds which tile decides whether they can,
which is the difficulty the study calibrates. The one further guarantee made here is
that the first turn is never dead, because a deal in which nobody can form any set
only ends in every player drawing until the pile is gone.
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from contexts.activities.domain.game.errors import DeckGenerationError, GameConfigInvalid
from contexts.activities.domain.game.lexicon import Lexicon, LexiconEntry
from contexts.activities.domain.game.model import MAX_SEATS, MAX_SET_SIZE, MIN_SEATS, Rules

_MAX_ATTEMPTS = 200


@dataclass(frozen=True, slots=True)
class Deal:
    tiles: tuple[str, ...]
    hands: tuple[tuple[int, ...], ...]
    pile: tuple[int, ...]


_Index = list[tuple[LexiconEntry, Counter[str]]]


def _index(lexicon: Lexicon, rules: Rules) -> _Index:
    """The permitted-size entries with the canonical tiles each needs.

    Built once per call site: a production pack holds thousands of entries and every
    consumer below scans them, so a caller that scans repeatedly passes the index in.
    """
    return [
        (entry, Counter(lexicon.canonical(part) for part in entry.parts))
        for entry in lexicon.entries(rules.unit)
        if rules.min_set_size <= len(entry.parts) <= MAX_SET_SIZE
    ]


def _buildable(index: _Index, lexicon: Lexicon, rack: Sequence[str]) -> list[LexiconEntry]:
    have = Counter(lexicon.canonical(value) for value in rack)
    return [entry for entry, needs in index if all(have[v] >= n for v, n in needs.items())]


def playable_entries(lexicon: Lexicon, rules: Rules, rack: Sequence[str]) -> list[LexiconEntry]:
    """Entries a rack can build on its own, ignoring order.

    Order is ignored for character tiles too: the player chooses the order, so
    holding the characters of a word is what matters.
    """
    return _buildable(_index(lexicon, rules), lexicon, rack)


def partition_exists(lexicon: Lexicon, rules: Rules, values: Sequence[str]) -> bool:
    """Whether ``values`` split exactly into entries of the permitted size.

    An independent check on a deal, not part of generating one, so a bug in the
    generator cannot also hide itself here.
    """
    by_value: dict[str, list[Counter[str]]] = {}
    for _, needs in _index(lexicon, rules):
        for value in needs:
            by_value.setdefault(value, []).append(needs)
    seen_dead: set[tuple[tuple[str, int], ...]] = set()

    def solve(remaining: Counter[str]) -> bool:
        live = {v: n for v, n in remaining.items() if n > 0}
        if not live:
            return True
        key = tuple(sorted(live.items()))
        if key in seen_dead:
            return False
        pivot = min(live)
        for needs in by_value.get(pivot, ()):
            if all(live.get(v, 0) >= n for v, n in needs.items()):
                nxt = Counter(live)
                nxt.subtract(needs)
                if solve(nxt):
                    return True
        seen_dead.add(key)
        return False

    return solve(Counter(lexicon.canonical(v) for v in values))


def generate_deal(
    lexicon: Lexicon,
    rules: Rules,
    *,
    seats: int,
    rack_size: int,
    pile_size: int,
    seed: int,
) -> Deal:
    """The same ``seed`` and arguments always give the same deal."""
    if not MIN_SEATS <= seats <= MAX_SEATS:
        raise GameConfigInvalid(f"a game needs {MIN_SEATS} to {MAX_SEATS} seats")
    if rack_size < 1 or pile_size < 0:
        raise GameConfigInvalid("rack_size must be positive and pile_size cannot be negative")
    total = seats * rack_size + pile_size

    index = _index(lexicon, rules)
    by_text: dict[str, LexiconEntry] = {}
    for entry, _ in index:
        by_text.setdefault(entry.text, entry)
    pool = list(by_text.values())
    rng = random.Random(seed)  # noqa: S311 - game variety, not a security boundary
    for _ in range(_MAX_ATTEMPTS):
        rng.shuffle(pool)
        values = _fill(pool, total, rules.min_set_size)
        if values is None:
            continue
        rng.shuffle(values)
        deal = _split(values, seats, rack_size)
        if any(_buildable(index, lexicon, [deal.tiles[t] for t in hand]) for hand in deal.hands):
            return deal
    raise DeckGenerationError(
        f"no playable deal of {total} tiles could be built from {len(pool)} lexicon entries"
    )


def _fill(pool: Sequence[LexiconEntry], total: int, min_size: int) -> list[str] | None:
    """Pick entries until exactly ``total`` tiles are used, or fail on this ordering."""
    remaining = total
    values: list[str] = []
    for entry in pool:
        size = len(entry.parts)
        if size <= remaining and (remaining == size or remaining - size >= min_size):
            values.extend(entry.parts)
            remaining -= size
            if remaining == 0:
                return values
    return None


def _split(values: list[str], seats: int, rack_size: int) -> Deal:
    ids = list(range(len(values)))
    hands = tuple(tuple(ids[s * rack_size : (s + 1) * rack_size]) for s in range(seats))
    return Deal(tiles=tuple(values), hands=hands, pile=tuple(ids[seats * rack_size :]))
