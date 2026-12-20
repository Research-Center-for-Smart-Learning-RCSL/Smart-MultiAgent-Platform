"""Generating and checking fixed deals for Chinese Rummy ([R30.57]).

Candidates come from the game's own deal generator, so a candidate is a deck that
splits into valid sets and leaves the first player something to play. The solver
then keeps only the deals a team can win and cannot win without taking sets
apart. What the research team receives is the list of kept deals; which of them a
study uses is their choice, made by naming the deal on a game type.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

from contexts.activities.domain.game import Lexicon, Rules, TileUnit, generate_deal
from contexts.activities.domain.game.deals import DealRules, DealSet, DealSpec, deal_set_to_dict
from contexts.activities.domain.game.errors import DeckGenerationError
from contexts.activities.domain.game.solver import SOLVER_VERSION, SolveResult, Verdict, solve

# The game's own turn clock plays no part in a deal's verdict; any value Rules accepts will do.
_ANY_TURN_SECONDS = 60


@dataclass(frozen=True, slots=True)
class Candidate:
    seed: int
    spec: DealSpec | None
    with_rearranging: SolveResult
    without_rearranging: SolveResult

    @property
    def accepted(self) -> bool:
        return self.spec is not None


def judge(
    lexicon: Lexicon,
    rules: DealRules,
    racks: list[list[str]],
    pile: list[str],
    *,
    budget: int,
) -> tuple[SolveResult, SolveResult, int]:
    """The two verdicts a deal needs, and the nodes they took."""

    def run(per_turn: int | None) -> Verdict:
        return solve(
            lexicon,
            unit=rules.unit,
            min_set_size=rules.min_set_size,
            max_dismantles_per_turn=per_turn,
            racks=racks,
            pile=pile,
            budget=budget,
        )

    # The cheap check first: most generated deals can be won without taking sets
    # apart, and those are rejected before the expensive search runs at all.
    without = run(0)
    if without.result is not SolveResult.NOT_WINNABLE:
        return SolveResult.UNKNOWN, without.result, without.nodes
    with_ = run(rules.max_dismantles_per_turn)
    return with_.result, without.result, with_.nodes + without.nodes


def candidates(
    lexicon: Lexicon,
    rules: DealRules,
    *,
    seats: int,
    rack_size: int,
    pile_size: int,
    first_seed: int,
    tries: int,
    budget: int,
    id_for: Callable[[int], str],
) -> Iterator[Candidate]:
    game_rules = Rules(
        unit=rules.unit,
        min_set_size=rules.min_set_size,
        max_dismantles=None,
        turn_seconds=_ANY_TURN_SECONDS,
        max_dismantles_per_turn=rules.max_dismantles_per_turn,
    )
    for seed in range(first_seed, first_seed + tries):
        try:
            deal = generate_deal(
                lexicon, game_rules, seats=seats, rack_size=rack_size, pile_size=pile_size, seed=seed
            )
        except DeckGenerationError:
            continue
        racks = [[deal.tiles[t] for t in hand] for hand in deal.hands]
        pile = [deal.tiles[t] for t in deal.pile]
        with_, without, nodes = judge(lexicon, rules, racks, pile, budget=budget)
        spec = None
        if with_ is SolveResult.WINNABLE and without is SolveResult.NOT_WINNABLE:
            spec = DealSpec(
                id=id_for(seed),
                racks=tuple(tuple(r) for r in racks),
                pile=tuple(pile),
                verification={
                    "solver": SOLVER_VERSION,
                    "with_rearranging": with_.value,
                    "without_rearranging": without.value,
                    "nodes": nodes,
                    "budget": budget,
                    "seed": seed,
                },
            )
        yield Candidate(seed, spec, with_, without)


def make_deal_set(lexicon_key: str, lexicon: Lexicon, rules: DealRules, deals: list[DealSpec]) -> DealSet:
    body = {
        "lexicon": lexicon_key,
        "lexicon_version": lexicon.version,
        "rules": rules.to_dict(),
        "deals": [{"id": d.id, "racks": d.racks, "pile": d.pile} for d in deals],
    }
    digest = hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return DealSet(
        version=f"deals-{digest[:12]}",
        lexicon=lexicon_key,
        lexicon_version=lexicon.version,
        rules=rules,
        deals=tuple(deals),
    )


def to_json(deal_set: DealSet) -> dict[str, Any]:
    return deal_set_to_dict(deal_set)


def rules_for(unit: str, min_set_size: int, max_dismantles_per_turn: int) -> DealRules:
    return DealRules(TileUnit(unit), min_set_size, max_dismantles_per_turn)


__all__ = ["Candidate", "candidates", "judge", "make_deal_set", "rules_for", "to_json"]
