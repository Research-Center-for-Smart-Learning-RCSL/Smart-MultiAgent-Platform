"""Can a team win a deal, and does it have to take sets apart to do it? ([R30.57])

The question a fixed deal must answer before a study uses it. The team is modelled
at its best: it cooperates, sees every rack and the order of the pile, and never
lets a clock run out, so a deal this search cannot win is one no real team can win.
A deal is worth studying when it is winnable and stops being winnable once taking
sets apart is forbidden: then winning needs the rearrangement the study observes.

Tiles are compared by canonical value, not by id. Two tiles of the same value are
interchangeable in every rule, so a search over values reaches the same verdicts
with far fewer states. The search is a depth-first walk with a memo of states
already shown to lose; it ends because every move either draws from a shrinking
pile, places at least one rack tile, or adds a pass, and passes end the game.

The search is exponential in the worst case, so it stops at a node budget and says
``unknown`` rather than guess.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from enum import StrEnum
from itertools import combinations

from contexts.activities.domain.game.lexicon import Lexicon
from contexts.activities.domain.game.model import MAX_SET_SIZE, TileUnit

SOLVER_VERSION = "1"

_Set = tuple[str, ...]
_Table = tuple[_Set, ...]
_Rack = tuple[str, ...]


class SolveResult(StrEnum):
    WINNABLE = "winnable"
    NOT_WINNABLE = "not_winnable"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class Verdict:
    result: SolveResult
    nodes: int


@dataclass(frozen=True, slots=True)
class _Entry:
    key: _Set
    need: tuple[tuple[str, int], ...]


class _BudgetSpent(Exception):
    pass


class _Index:
    """The lexicon's entries of permitted size, keyed for the search."""

    def __init__(self, lexicon: Lexicon, unit: TileUnit, min_set_size: int) -> None:
        self.lexicon = lexicon
        seen: dict[_Set, _Entry] = {}
        for entry in lexicon.entries(unit):
            if not min_set_size <= len(entry.parts) <= MAX_SET_SIZE:
                continue
            parts = tuple(lexicon.canonical(p) for p in entry.parts)
            # A set is searched as the multiset of its tiles, for words too. What a
            # set can become later depends only on which tiles it holds, and a team
            # playing at its best lays a word in a valid order the first time, so
            # two words from the same tiles are one choice, not two.
            key = tuple(sorted(parts))
            seen.setdefault(key, _Entry(key, tuple(sorted(Counter(parts).items()))))
        self.entries = tuple(seen.values())
        by_value: dict[str, list[_Entry]] = {}
        for item in self.entries:
            for value, _ in item.need:
                by_value.setdefault(value, []).append(item)
        self.by_value = by_value


def _fits(need: tuple[tuple[str, int], ...], have: Counter[str]) -> bool:
    return all(have[v] >= n for v, n in need)


def solve(
    lexicon: Lexicon,
    *,
    unit: TileUnit,
    min_set_size: int,
    max_dismantles_per_turn: int | None,
    racks: Sequence[Sequence[str]],
    pile: Sequence[str],
    budget: int = 200_000,
) -> Verdict:
    """Whether a perfect cooperative team can empty every rack of this deal."""
    index = _Index(lexicon, unit, min_set_size)
    search = _Search(index, max_dismantles_per_turn, budget)
    canon = lexicon.canonical
    start_racks = tuple(tuple(sorted(canon(v) for v in rack)) for rack in racks)
    start_pile = tuple(canon(v) for v in pile)
    if max_dismantles_per_turn == 0 and not _could_split_without_rearranging(index, start_racks, start_pile):
        return Verdict(SolveResult.NOT_WINNABLE, 0)
    try:
        won = search.wins((), start_racks, start_pile, 0, 0, 0)
    except _BudgetSpent:
        return Verdict(SolveResult.UNKNOWN, search.nodes)
    return Verdict(SolveResult.WINNABLE if won else SolveResult.NOT_WINNABLE, search.nodes)


_MAX_RELAXED_PILE = 14


def _could_split_without_rearranging(index: _Index, racks: tuple[_Rack, ...], pile: tuple[str, ...]) -> bool:
    """A necessary condition for winning when no set may be taken apart.

    Without taking sets apart a tile never leaves the hand that held it except into a
    set made only of that hand's tiles, so a win needs some first stretch of the pile
    shared out so that every hand, with its share, splits exactly into sets. Turn
    order and the clock are ignored, which only makes the condition easier to meet:
    when it fails the deal is certainly not winnable this way, and when it holds the
    full search decides. A long pile is not relaxed, since the shares grow as
    seats to the power of its length.
    """
    if len(pile) > _MAX_RELAXED_PILE:
        return True
    splits: dict[tuple[str, ...], bool] = {}

    def splits_into_sets(values: Counter[str]) -> bool:
        live = +values
        if not live:
            return True
        key = tuple(sorted(live.elements()))
        if key in splits:
            return splits[key]
        pivot = min(live)
        ok = any(
            splits_into_sets(live - Counter(dict(item.need)))
            for item in index.by_value.get(pivot, ())
            if _fits(item.need, live)
        )
        splits[key] = ok
        return ok

    seats = len(racks)
    for drawn in range(len(pile) + 1):
        # Which shares of pile[:drawn] let each hand split; masks over the prefix.
        per_seat: list[set[int]] = []
        for rack in racks:
            ok_masks = set()
            for mask in range(1 << drawn):
                hand = Counter(rack)
                hand.update(pile[i] for i in range(drawn) if mask >> i & 1)
                if splits_into_sets(hand):
                    ok_masks.add(mask)
            per_seat.append(ok_masks)
        full = (1 << drawn) - 1
        reachable = {0}
        for seat in range(seats):
            reachable = {r | m for r in reachable for m in per_seat[seat] if not r & m}
        if full in reachable:
            return True
    return False


class _Search:
    def __init__(self, index: _Index, per_turn: int | None, budget: int) -> None:
        self.index = index
        self.per_turn = per_turn
        self.budget = budget
        self.nodes = 0
        self.lost: set[tuple[_Table, tuple[_Rack, ...], int, int, int]] = set()

    def wins(
        self,
        table: _Table,
        racks: tuple[_Rack, ...],
        pile: tuple[str, ...],
        drawn: int,
        seat: int,
        passes: int,
    ) -> bool:
        if all(not rack for rack in racks):
            return True
        # With no set ever taken apart, the table only grows and nothing on it can
        # be used again, so it does not decide what can still happen: dropping it
        # from the memo is what makes "not winnable without rearranging" provable.
        key = (table if self.per_turn != 0 else (), racks, drawn, seat, passes)
        if key in self.lost:
            return False
        self.nodes += 1
        if self.nodes > self.budget:
            raise _BudgetSpent
        rack = racks[seat]
        for new_table, new_rack in self._plays(table, rack):
            nxt = _replace(racks, seat, new_rack)
            if self.wins(new_table, nxt, pile, drawn, _next_seat(nxt, seat), 0):
                return True
        if drawn < len(pile):
            grown = tuple(sorted((*rack, pile[drawn])))
            nxt = _replace(racks, seat, grown)
            if self.wins(table, nxt, pile, drawn + 1, _next_seat(nxt, seat), 0):
                return True
        else:
            holders = sum(1 for r in racks if r)
            if passes + 1 < holders and self.wins(
                table, racks, pile, drawn, _next_seat(racks, seat), passes + 1
            ):
                return True
        self.lost.add(key)
        return False

    def _plays(self, table: _Table, rack: _Rack) -> list[tuple[_Table, _Rack]]:
        """Every distinct table and rack a legal play leads to, most tiles placed first."""
        have = Counter(rack)
        limit = len(table) if self.per_turn is None else min(self.per_turn, len(table))
        outcomes: dict[tuple[_Table, _Rack], int] = {}
        for taken in range(limit + 1):
            seen_choice: set[tuple[_Set, ...]] = set()
            for chosen in combinations(range(len(table)), taken):
                picked = tuple(sorted(table[i] for i in chosen))
                if picked in seen_choice:
                    continue
                seen_choice.add(picked)
                kept = [s for i, s in enumerate(table) if i not in chosen]
                loose: Counter[str] = Counter(v for s in picked for v in s)
                for built, left in self._cover(loose, have):
                    for extra, rest in self._from_rack(left):
                        if sum(rest.values()) == len(rack):
                            continue
                        new_table = tuple(sorted((*kept, *built, *extra)))
                        new_rack = tuple(sorted(rest.elements()))
                        outcomes.setdefault((new_table, new_rack), len(rack) - len(new_rack))
                        self.nodes += 1
                        if self.nodes > self.budget:
                            raise _BudgetSpent
        return sorted(outcomes, key=lambda o: -outcomes[o])

    def _cover(self, loose: Counter[str], rack: Counter[str]) -> Iterator[tuple[list[_Set], Counter[str]]]:
        """Ways to place every loose table tile, helped by rack tiles."""
        live = +loose
        if not live:
            yield [], rack
            return
        pivot = min(live)
        pool = live + rack
        for item in self.index.by_value.get(pivot, ()):
            if not _fits(item.need, pool):
                continue
            # Loose tiles first: a rack tile of the same value used instead would
            # leave the loose one to place elsewhere, which is the same outcome.
            from_loose: Counter[str] = Counter()
            from_rack: Counter[str] = Counter()
            for value, n in item.need:
                own = min(live[value], n)
                from_loose[value] = own
                from_rack[value] = n - own
            for rest, left in self._cover(live - from_loose, rack - from_rack):
                yield [item.key, *rest], left

    def _from_rack(self, rack: Counter[str]) -> Iterator[tuple[list[_Set], Counter[str]]]:
        """Further sets built from rack tiles alone, as a multiset of entries.

        Entries are taken in one fixed order with repetition allowed, so each
        multiset of sets is produced once and not once per ordering.
        """
        candidates = [
            item
            for item in {
                item.key: item for v in set(+rack) for item in self.index.by_value.get(v, ())
            }.values()
            if _fits(item.need, rack)
        ]
        candidates.sort(key=lambda e: e.key)

        def walk(left: Counter[str], start: int) -> Iterator[tuple[list[_Set], Counter[str]]]:
            yield [], left
            for position in range(start, len(candidates)):
                item = candidates[position]
                if _fits(item.need, left):
                    for rest, remaining in walk(left - Counter(dict(item.need)), position):
                        yield [item.key, *rest], remaining

        yield from walk(rack, 0)


def _replace(racks: tuple[_Rack, ...], seat: int, rack: _Rack) -> tuple[_Rack, ...]:
    return tuple(rack if i == seat else r for i, r in enumerate(racks))


def _next_seat(racks: tuple[_Rack, ...], seat: int) -> int:
    for step in range(1, len(racks) + 1):
        nxt = (seat + step) % len(racks)
        if racks[nxt]:
            return nxt
    return seat


__all__ = ["SOLVER_VERSION", "SolveResult", "Verdict", "solve"]
