"""Deal generation and the lexicon pack ([R30.51], [R30.55]).

AC-2 and AC-6 of docs/tasks/2026-12-14-chinese-rummy-activity. The deck check is
done by ``partition_exists``, which does not share code with the generator, and a
negative case proves it can fail so a green result means something.
"""

from __future__ import annotations

import datetime as dt
import json
import random
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from contexts.activities.domain.game import (
    Deal,
    GameState,
    Lexicon,
    LexiconEntry,
    PackLexicon,
    Rules,
    Structure,
    TileUnit,
    draw,
    expire_turns,
    generate_deal,
    partition_exists,
    play,
    playable_entries,
    start_game,
)
from contexts.activities.domain.game.errors import (
    DeckGenerationError,
    GameConfigInvalid,
    GameRuleError,
    LexiconInvalid,
)
from contexts.activities.infrastructure.lexicon_pack import (
    MAX_PACK_BYTES,
    load_lexicon_pack,
    parse_lexicon_pack,
)

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "rummy"
_NOW = dt.datetime(2026, 12, 14, 9, 0, tzinfo=dt.UTC)


@pytest.fixture(scope="module")
def lexicon() -> PackLexicon:
    return load_lexicon_pack(_FIXTURES, "fixture")


def _rules(unit: TileUnit, min_set_size: int) -> Rules:
    return Rules(unit=unit, min_set_size=min_set_size, max_dismantles=None, turn_seconds=60)


_CONFIGS = [
    (TileUnit.COMPONENT, 2),
    (TileUnit.COMPONENT, 3),
    (TileUnit.CHARACTER, 2),
    (TileUnit.CHARACTER, 3),
]


def _values(deal: Deal, ids: tuple[int, ...]) -> list[str]:
    return [deal.tiles[i] for i in ids]


class TestGenerateDeal:
    @pytest.mark.parametrize(("unit", "min_size"), _CONFIGS)
    def test_every_deck_partitions_into_valid_sets(
        self, lexicon: PackLexicon, unit: TileUnit, min_size: int
    ) -> None:
        rules = _rules(unit, min_size)
        for seed in range(25):
            deal = generate_deal(lexicon, rules, seats=3, rack_size=5, pile_size=3, seed=seed)
            assert partition_exists(lexicon, rules, list(deal.tiles)), (seed, deal.tiles)

    @pytest.mark.parametrize(("unit", "min_size"), _CONFIGS)
    def test_the_deal_is_complete_and_sized(
        self, lexicon: PackLexicon, unit: TileUnit, min_size: int
    ) -> None:
        deal = generate_deal(lexicon, _rules(unit, min_size), seats=3, rack_size=5, pile_size=3, seed=1)
        everything = [t for hand in deal.hands for t in hand] + list(deal.pile)
        assert sorted(everything) == list(range(len(deal.tiles))) == list(range(18))
        assert [len(h) for h in deal.hands] == [5, 5, 5]
        assert len(deal.pile) == 3

    @pytest.mark.parametrize(("unit", "min_size"), _CONFIGS)
    def test_the_first_turn_is_never_dead(self, lexicon: PackLexicon, unit: TileUnit, min_size: int) -> None:
        rules = _rules(unit, min_size)
        for seed in range(25):
            deal = generate_deal(lexicon, rules, seats=3, rack_size=5, pile_size=3, seed=seed)
            assert any(playable_entries(lexicon, rules, _values(deal, hand)) for hand in deal.hands), seed

    def test_the_same_seed_gives_the_same_deal_and_another_seed_a_different_one(
        self, lexicon: PackLexicon
    ) -> None:
        rules = _rules(TileUnit.COMPONENT, 2)
        args = {"seats": 3, "rack_size": 5, "pile_size": 3}
        first = generate_deal(lexicon, rules, seed=7, **args)
        assert generate_deal(lexicon, rules, seed=7, **args) == first
        assert any(generate_deal(lexicon, rules, seed=s, **args) != first for s in range(8, 20))

    def test_a_deal_starts_a_game(self, lexicon: PackLexicon) -> None:
        rules = _rules(TileUnit.COMPONENT, 2)
        deal = generate_deal(lexicon, rules, seats=3, rack_size=5, pile_size=3, seed=3)
        state = start_game(rules=rules, tiles=deal.tiles, hands=deal.hands, pile=deal.pile, now=_NOW)
        assert state.active
        assert state.seats == 3

    @pytest.mark.parametrize(
        ("seats", "rack_size", "pile_size"),
        [(1, 5, 0), (11, 2, 0), (3, 0, 0), (3, 5, -1)],
    )
    def test_out_of_range_arguments_are_rejected(
        self, lexicon: PackLexicon, seats: int, rack_size: int, pile_size: int
    ) -> None:
        with pytest.raises(GameConfigInvalid):
            generate_deal(
                lexicon,
                _rules(TileUnit.COMPONENT, 2),
                seats=seats,
                rack_size=rack_size,
                pile_size=pile_size,
                seed=0,
            )

    def test_a_lexicon_too_small_for_the_request_fails_clearly(self) -> None:
        tiny = PackLexicon(
            version="tiny",
            entries={TileUnit.COMPONENT: [LexiconEntry("明", ("日", "月"))]},
        )
        with pytest.raises(DeckGenerationError):
            generate_deal(tiny, _rules(TileUnit.COMPONENT, 2), seats=3, rack_size=5, pile_size=3, seed=0)

    def test_entries_below_the_minimum_size_are_never_dealt(self, lexicon: PackLexicon) -> None:
        rules = _rules(TileUnit.COMPONENT, 3)
        three_part = {e.text for e in lexicon.entries(TileUnit.COMPONENT) if len(e.parts) >= 3}
        assert "明" not in three_part
        deal = generate_deal(lexicon, rules, seats=3, rack_size=5, pile_size=3, seed=2)
        assert partition_exists(lexicon, rules, list(deal.tiles))


class TestPartitionCheck:
    def test_a_stray_tile_breaks_the_partition(self, lexicon: PackLexicon) -> None:
        rules = _rules(TileUnit.COMPONENT, 2)
        assert partition_exists(lexicon, rules, ["日", "月", "木", "木"])
        assert not partition_exists(lexicon, rules, ["日", "月", "木", "龜"])

    def test_the_minimum_size_matters(self, lexicon: PackLexicon) -> None:
        assert partition_exists(lexicon, _rules(TileUnit.COMPONENT, 2), ["日", "月"])
        assert not partition_exists(lexicon, _rules(TileUnit.COMPONENT, 3), ["日", "月"])

    def test_variant_forms_partition_through_equivalence(self, lexicon: PackLexicon) -> None:
        assert partition_exists(lexicon, _rules(TileUnit.COMPONENT, 2), ["人", "木"])

    def test_a_repeated_character_is_counted_not_collapsed(self, lexicon: PackLexicon) -> None:
        rules = _rules(TileUnit.CHARACTER, 4)
        assert partition_exists(lexicon, rules, list("自言自語"))
        assert not partition_exists(lexicon, rules, list("自言語語"))


class TestPlayableEntries:
    def test_lists_what_a_rack_can_build_on_its_own(self, lexicon: PackLexicon) -> None:
        rules = _rules(TileUnit.COMPONENT, 2)
        found = {e.text for e in playable_entries(lexicon, rules, ["日", "月", "亻", "木"])}
        assert found == {"明", "休"}

    def test_needs_enough_copies_of_a_tile(self, lexicon: PackLexicon) -> None:
        rules = _rules(TileUnit.COMPONENT, 2)
        assert "林" not in {e.text for e in playable_entries(lexicon, rules, ["木", "日"])}
        assert "林" in {e.text for e in playable_entries(lexicon, rules, ["木", "木"])}


def _playout(lexicon: Lexicon, rules: Rules, seed: int) -> GameState:
    """Play a game to its end with random but legal moves, checking invariants each turn."""
    rng = random.Random(seed)
    deal = generate_deal(lexicon, rules, seats=3, rack_size=5, pile_size=3, seed=seed)
    state = start_game(rules=rules, tiles=deal.tiles, hands=deal.hands, pile=deal.pile, now=_NOW)
    now = _NOW
    previous = state.version
    for _ in range(200):
        if not state.active:
            break
        now += dt.timedelta(seconds=rng.choice([5, 5, 5, 90]))
        state, _ = expire_turns(state, now=now)
        if not state.active:
            break
        hand = [state.tiles[t] for t in state.hands[state.seat]]
        options = playable_entries(lexicon, rules, hand)
        if options and rng.random() < 0.8:
            entry = rng.choice(options)
            table = [list(s) for s in state.table] + [_ids_for(state, entry)]
            outcome = play(state, lexicon, seat=state.seat, base_version=state.version, table=table, now=now)
        else:
            outcome = draw(state, seat=state.seat, base_version=state.version, now=now)
        state = outcome.state
        assert state.version > previous
        previous = state.version
        ids = [t for h in state.hands for t in h] + list(state.pile) + [t for s in state.table for t in s]
        assert sorted(ids) == list(range(len(state.tiles)))
    return state


def _ids_for(state: GameState, entry: LexiconEntry) -> list[int]:
    """Tile ids in the acting player's rack that show the entry's parts, in order."""
    free = list(state.hands[state.seat])
    chosen: list[int] = []
    for part in entry.parts:
        tile = next(t for t in free if state.tiles[t] == part)
        free.remove(tile)
        chosen.append(tile)
    return chosen


class TestRandomPlayouts:
    @pytest.mark.parametrize(("unit", "min_size"), _CONFIGS)
    def test_tiles_are_conserved_and_every_game_ends(
        self, lexicon: PackLexicon, unit: TileUnit, min_size: int
    ) -> None:
        rules = _rules(unit, min_size)
        for seed in range(40):
            final = _playout(lexicon, rules, seed)
            assert not final.active, seed
            assert final.end_reason is not None

    def test_a_rejected_move_never_changes_a_playout_state(self, lexicon: PackLexicon) -> None:
        rules = _rules(TileUnit.COMPONENT, 2)
        deal = generate_deal(lexicon, rules, seats=3, rack_size=5, pile_size=3, seed=11)
        state = start_game(rules=rules, tiles=deal.tiles, hands=deal.hands, pile=deal.pile, now=_NOW)
        with pytest.raises(GameRuleError):
            play(state, lexicon, seat=0, base_version=0, table=[[0, 0]], now=_NOW)
        assert state.version == 0
        assert state.table == ()


class TestPack:
    def test_the_fixture_loads(self, lexicon: PackLexicon) -> None:
        assert lexicon.version == "fixture-1"
        assert len(lexicon.entries(TileUnit.COMPONENT)) == 27
        assert len(lexicon.entries(TileUnit.CHARACTER)) == 23

    def test_character_parts_default_to_the_characters_of_the_text(self, lexicon: PackLexicon) -> None:
        entry = next(e for e in lexicon.entries(TileUnit.CHARACTER) if e.text == "圖書館")
        assert entry.parts == ("圖", "書", "館")

    def test_ambiguous_component_sets_return_every_form(self, lexicon: PackLexicon) -> None:
        assert set(lexicon.forms(TileUnit.COMPONENT, ["口", "木"])) == {"杏", "呆"}

    def test_a_set_the_pack_does_not_know_forms_nothing(self, lexicon: PackLexicon) -> None:
        assert lexicon.forms(TileUnit.COMPONENT, ["日", "木"]) == ()
        assert lexicon.forms(TileUnit.CHARACTER, ["明", "光"]) == ()

    def test_a_format_1_pack_has_no_structure_and_no_placed_forms(self, lexicon: PackLexicon) -> None:
        assert not lexicon.has_structure()
        assert lexicon.placed_forms(["口", "木"], Structure.LEFT_RIGHT) == ()

    def test_a_placed_lookup_needs_the_order_and_the_structure(self) -> None:
        lexicon = parse_lexicon_pack(
            {
                "format": 2,
                "version": "placed-1",
                "equivalents": [["阝", "邑"]],
                "component": [
                    {"text": "召", "parts": ["刀", "口"], "structure": "tb"},
                    {"text": "叨", "parts": ["口", "刀"], "structure": "lr"},
                    {"text": "只", "parts": ["口", "八"], "structure": "tb"},
                    {"text": "叭", "parts": ["口", "八"], "structure": "lr"},
                    {"text": "邵", "parts": ["召", "阝"], "structure": "lr"},
                ],
            }
        )

        assert lexicon.has_structure()
        assert lexicon.placed_forms(["刀", "口"], Structure.TOP_BOTTOM) == ("召",)
        assert lexicon.placed_forms(["刀", "口"], Structure.LEFT_RIGHT) == ()
        assert lexicon.placed_forms(["口", "刀"], Structure.LEFT_RIGHT) == ("叨",)
        assert lexicon.placed_forms(["口", "八"], Structure.TOP_BOTTOM) == ("只",)
        assert lexicon.placed_forms(["口", "八"], Structure.LEFT_RIGHT) == ("叭",)
        assert lexicon.placed_forms(["召", "邑"], Structure.LEFT_RIGHT) == ("邵",)
        assert lexicon.forms(TileUnit.COMPONENT, ["口", "八"]) == ("只", "叭")

    def test_a_pack_with_one_component_entry_lacking_a_structure_is_not_placed(self) -> None:
        lexicon = parse_lexicon_pack(
            {
                "format": 2,
                "version": "mixed-1",
                "component": [
                    {"text": "召", "parts": ["刀", "口"], "structure": "tb"},
                    {"text": "休", "parts": ["亻", "木"]},
                ],
            }
        )

        assert not lexicon.has_structure()

    def test_a_missing_pack_is_reported_not_raised_raw(self, tmp_path: Path) -> None:
        with pytest.raises(LexiconInvalid, match="not available"):
            load_lexicon_pack(tmp_path, "absent")

    @pytest.mark.parametrize("key", ["../fixture", "a/b", "", "a.json", "x" * 65, "..\\fixture"])
    def test_a_key_cannot_leave_the_directory(self, key: str) -> None:
        with pytest.raises(LexiconInvalid, match="lexicon key"):
            load_lexicon_pack(_FIXTURES, key)

    def test_an_oversized_pack_is_refused_before_it_is_read(self, tmp_path: Path) -> None:
        (tmp_path / "big.json").write_bytes(b" " * (MAX_PACK_BYTES + 1))
        with pytest.raises(LexiconInvalid, match="larger"):
            load_lexicon_pack(tmp_path, "big")

    def test_a_pack_nested_beyond_what_the_parser_survives_is_refused_not_crashed(
        self, tmp_path: Path
    ) -> None:
        (tmp_path / "deep.json").write_text("[" * 200_000 + "]" * 200_000, encoding="utf-8")
        with pytest.raises(LexiconInvalid, match="not readable"):
            load_lexicon_pack(tmp_path, "deep")

    def test_unreadable_json_is_refused(self, tmp_path: Path) -> None:
        (tmp_path / "bad.json").write_text("{not json", encoding="utf-8")
        with pytest.raises(LexiconInvalid, match="not readable"):
            load_lexicon_pack(tmp_path, "bad")

    @pytest.mark.parametrize(
        "mutate",
        [
            lambda d: d.update(format=3),
            lambda d: d["component"].append({"text": "x", "parts": ["a", "b"], "structure": "lr"}),
            lambda d: d.update(format=2) or d["character"].append({"text": "光明", "structure": "lr"}),
            lambda d: (
                d.update(format=2)
                or d["component"].append({"text": "x", "parts": ["a", "b", "c"], "structure": "lr"})
            ),
            lambda d: (
                d.update(format=2)
                or d["component"].append({"text": "x", "parts": ["a", "b"], "structure": "in"})
            ),
            lambda d: d.update(version=""),
            lambda d: d.update(unknown=1),
            lambda d: d["component"].append({"text": "x"}),
            lambda d: d["component"].append({"text": "x", "parts": ["a"]}),
            lambda d: d["component"].append({"text": "x", "parts": list("abcdefg")}),
            lambda d: d["component"].append({"text": "x", "parts": ["a", ""]}),
            lambda d: d["component"].append({"text": "", "parts": ["a", "b"]}),
            lambda d: d["character"].append({"text": "字"}),
            lambda d: d.update(equivalents=[["亻"]]),
            lambda d: d.update(equivalents=[["亻", "人"], ["人", "仁"]]),
        ],
    )
    def test_malformed_packs_are_rejected_at_load(self, mutate: Callable[[dict[str, Any]], object]) -> None:
        data = json.loads((_FIXTURES / "fixture.json").read_text(encoding="utf-8"))
        mutate(data)
        with pytest.raises(LexiconInvalid):
            parse_lexicon_pack(data)
