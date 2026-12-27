"""Component sets judged on order and structure (phase 3, AC-2, AC-3, AC-5, AC-6).

docs/tasks/2026-12-27-chinese-rummy-phase3-placement-and-copy. In a game that judges
placement a two-component set carries a structure, left-right or top-bottom, and its
tiles are in reading order; it forms a character only when both match. A set whose
tiles form a character only in another placement is a ``MisplacedSet``.
"""

from __future__ import annotations

import datetime as dt

import pytest

from contexts.activities.domain.game import (
    GameState,
    LexiconEntry,
    PackLexicon,
    Rules,
    Structure,
    TileUnit,
    check_staging,
    play,
    start_game,
)
from contexts.activities.domain.game.config import parse_game_config
from contexts.activities.domain.game.errors import (
    DismantleLimitExceeded,
    GameConfigInvalid,
    InvalidSet,
    MisplacedSet,
    SetStructureInvalid,
)

LR, TB = Structure.LEFT_RIGHT, Structure.TOP_BOTTOM
_T0 = dt.datetime(2026, 12, 27, 9, 0, tzinfo=dt.UTC)

# ids: 0 刀, 1 口, 2 口, 3 八, 4 木, 5 木, 6 刀, 7 日, 8 八
_TILES = ["刀", "口", "口", "八", "木", "木", "刀", "日", "八"]


def _lexicon() -> PackLexicon:
    component = [
        LexiconEntry("召", ("刀", "口"), TB),
        LexiconEntry("叨", ("口", "刀"), LR),
        LexiconEntry("只", ("口", "八"), TB),
        LexiconEntry("叭", ("口", "八"), LR),
        LexiconEntry("林", ("木", "木"), LR),
        LexiconEntry("森", ("木", "木", "木")),
    ]
    return PackLexicon(version="placed", entries={TileUnit.COMPONENT: component})


def _game(*, placement: bool = True, per_turn: int | None = None) -> GameState:
    rules = Rules(
        unit=TileUnit.COMPONENT,
        min_set_size=2,
        max_dismantles=None,
        turn_seconds=60,
        max_dismantles_per_turn=per_turn,
        placement=placement,
    )
    return start_game(rules=rules, tiles=_TILES, hands=[[0, 1, 3, 4, 5], [2, 6, 7, 8]], pile=[], now=_T0)


def _play(state: GameState, table: list[list[int]], structures: list[Structure | None] | None) -> GameState:
    return play(
        state,
        _lexicon(),
        seat=state.seat,
        base_version=state.version,
        table=table,
        structures=structures,
        now=_T0,
    ).state


class TestForms:
    def test_the_order_and_the_structure_decide_the_character(self) -> None:
        assert _play(_game(), [[0, 1]], [TB]).table == ((0, 1),)
        assert _play(_game(), [[1, 0]], [LR]).table == ((1, 0),)
        assert _play(_game(), [[1, 3]], [TB]).structures == (TB,)
        assert _play(_game(), [[1, 3]], [LR]).structures == (LR,)

    @pytest.mark.parametrize(
        ("table", "structure"),
        [([[0, 1]], LR), ([[1, 0]], TB), ([[4, 0]], LR)],
        ids=["刀口 side by side", "口刀 stacked", "木刀"],
    )
    def test_a_set_in_the_wrong_placement_is_refused(
        self, table: list[list[int]], structure: Structure
    ) -> None:
        with pytest.raises(InvalidSet):
            _play(_game(), table, [structure])

    def test_tiles_that_form_a_character_elsewhere_are_misplaced(self) -> None:
        with pytest.raises(MisplacedSet) as caught:
            _play(_game(), [[0, 1]], [LR])
        assert caught.value.set_index == 0
        assert caught.value.public_code == InvalidSet.code

    def test_tiles_that_form_nothing_in_any_placement_are_only_invalid(self) -> None:
        with pytest.raises(InvalidSet) as caught:
            _play(_game(), [[4, 0]], [LR])
        assert type(caught.value) is InvalidSet

    def test_a_set_of_three_takes_no_structure(self) -> None:
        state = _play(_game(), [[1, 3]], [TB])
        with pytest.raises(SetStructureInvalid):
            _play(state, [[1, 3], [2, 6, 7]], [TB, TB])
        with pytest.raises(InvalidSet):
            _play(state, [[1, 3], [2, 6, 7]], [TB, None])

    def test_without_placement_every_order_forms_what_it_forms_today(self) -> None:
        state = _play(_game(placement=False), [[1, 0]], None)
        assert state.table == ((0, 1),)
        assert state.structures == ()


class TestRequestShape:
    @pytest.mark.parametrize(
        "structures",
        [None, [None], [LR, LR], []],
        ids=["omitted", "missing on a pair", "one too many", "none"],
    )
    def test_a_pair_needs_exactly_one_structure(self, structures: list[Structure | None] | None) -> None:
        with pytest.raises(SetStructureInvalid):
            _play(_game(), [[0, 1]], structures)

    def test_a_game_without_placement_takes_no_structure(self) -> None:
        with pytest.raises(SetStructureInvalid):
            _play(_game(placement=False), [[0, 1]], [TB])

    def test_a_malformed_request_changes_nothing(self) -> None:
        state = _game()
        with pytest.raises(SetStructureInvalid):
            _play(state, [[0, 1]], [None])
        assert state.table == ()
        assert state.version == 0


class TestTable:
    def test_order_and_structure_are_kept_and_logged(self) -> None:
        outcome = play(
            _game(), _lexicon(), seat=0, base_version=0, table=[[4, 5], [1, 0]], structures=[LR, LR], now=_T0
        )
        assert outcome.state.table == ((1, 0), (4, 5))
        assert outcome.state.structures == (LR, LR)
        assert outcome.move.added == ((1, 0), (4, 5))
        assert outcome.move.added_structures == (LR, LR)

    def test_restructuring_a_committed_set_is_not_taking_it_apart(self) -> None:
        state = _play(_game(per_turn=0), [[0, 1]], [TB])
        outcome = play(
            state,
            _lexicon(),
            seat=1,
            base_version=state.version,
            table=[[1, 0], [2, 6]],
            structures=[LR, LR],
            now=_T0,
        )
        assert outcome.state.dismantles_used == 0
        assert outcome.move.removed == ()
        assert outcome.state.structures[outcome.state.table.index((1, 0))] is LR

    def test_restructuring_is_still_judged(self) -> None:
        state = _play(_game(), [[0, 1]], [TB])
        with pytest.raises(MisplacedSet):
            play(
                state,
                _lexicon(),
                seat=1,
                base_version=state.version,
                table=[[0, 1], [2, 6]],
                structures=[LR, LR],
                now=_T0,
            )

    def test_taking_a_set_apart_is_still_counted_and_its_structure_logged(self) -> None:
        state = _play(_game(per_turn=1), [[0, 1]], [TB])
        outcome = play(
            state,
            _lexicon(),
            seat=1,
            base_version=state.version,
            table=[[2, 0], [1, 8]],
            structures=[LR, TB],
            now=_T0,
        )
        assert outcome.move.removed == ((0, 1),)
        assert outcome.move.removed_structures == (TB,)
        assert outcome.state.dismantles_used == 1

    def test_the_dismantle_limit_still_applies(self) -> None:
        state = _play(_game(per_turn=0), [[0, 1]], [TB])
        with pytest.raises(DismantleLimitExceeded):
            play(
                state,
                _lexicon(),
                seat=1,
                base_version=state.version,
                table=[[2, 0], [1, 8]],
                structures=[LR, TB],
                now=_T0,
            )


class TestStaging:
    def test_a_set_in_progress_may_carry_any_structure(self) -> None:
        check_staging(_game(), seat=0, base_version=0, sets=[[0], [1, 3, 4]], loose=[], structures=[LR, TB])

    def test_staging_needs_one_structure_per_set(self) -> None:
        with pytest.raises(SetStructureInvalid):
            check_staging(_game(), seat=0, base_version=0, sets=[[0, 1]], loose=[], structures=[])

    def test_staging_in_a_game_without_placement_takes_none(self) -> None:
        with pytest.raises(SetStructureInvalid):
            check_staging(
                _game(placement=False), seat=0, base_version=0, sets=[[0, 1]], loose=[], structures=[LR]
            )


_BASE: dict[str, object] = {
    "unit": "component",
    "min_set_size": 2,
    "turn_seconds": 60,
    "lexicon": "components",
}


class TestConfig:
    def test_placement_is_off_unless_set_and_stored_only_when_on(self) -> None:
        assert parse_game_config(_BASE).placement is False
        assert "placement" not in parse_game_config(_BASE).to_dict()
        assert "placement" not in parse_game_config({**_BASE, "placement": False}).to_dict()
        on = parse_game_config({**_BASE, "placement": True})
        assert on.to_dict()["placement"] is True
        assert on.rules().placement is True

    @pytest.mark.parametrize("value", ["yes", 1, None])
    def test_placement_is_a_boolean(self, value: object) -> None:
        with pytest.raises(GameConfigInvalid, match="placement"):
            parse_game_config({**_BASE, "placement": value})

    def test_placement_is_only_for_component_tiles(self) -> None:
        with pytest.raises(GameConfigInvalid, match="placement"):
            parse_game_config({**_BASE, "unit": "character", "placement": True})
        with pytest.raises(GameConfigInvalid, match="placement"):
            Rules(
                unit=TileUnit.CHARACTER, min_set_size=2, max_dismantles=None, turn_seconds=60, placement=True
            )
