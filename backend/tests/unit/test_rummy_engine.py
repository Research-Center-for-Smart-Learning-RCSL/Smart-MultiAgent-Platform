"""The Chinese Rummy rule engine ([R30.51]).

AC-1 and AC-3 of docs/tasks/2026-12-14-chinese-rummy-activity: the legal play and
each distinct rejection, the draw and pass rules, turn expiry and the three ways a
game ends. The engine is pure, so none of this needs a database.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import replace

import pytest

from contexts.activities.domain.game import (
    EndReason,
    GameState,
    GameStatus,
    LexiconEntry,
    MoveKind,
    PackLexicon,
    Rules,
    TileUnit,
    draw,
    expire_turns,
    finish,
    play,
    start_game,
)
from contexts.activities.domain.game.errors import (
    DismantleLimitExceeded,
    DuplicateTile,
    GameConfigInvalid,
    GameFinished,
    GameNotYourTurn,
    GameRuleError,
    GameVersionConflict,
    InvalidSet,
    NoTilePlayed,
    SetTooLarge,
    SetTooSmall,
    TableTileRemoved,
    TileNotInRack,
    UnknownTile,
)

_T0 = dt.datetime(2026, 12, 14, 9, 0, tzinfo=dt.UTC)
_TURN = 60


def _at(seconds: int) -> dt.datetime:
    return _T0 + dt.timedelta(seconds=seconds)


def _lexicon() -> PackLexicon:
    component = {
        "林": ("木", "木"),
        "明": ("日", "月"),
        "休": ("亻", "木"),
        "好": ("女", "子"),
        "杏": ("木", "口"),
        "相": ("木", "目"),
        "森": ("木", "木", "木"),
    }
    character = {"光明": ("光", "明"), "天空": ("天", "空")}
    return PackLexicon(
        version="test",
        entries={
            TileUnit.COMPONENT: [LexiconEntry(t, p) for t, p in component.items()],
            TileUnit.CHARACTER: [LexiconEntry(t, p) for t, p in character.items()],
        },
        equivalents=[["亻", "人"]],
    )


def _rules(
    *,
    unit: TileUnit = TileUnit.COMPONENT,
    min_set_size: int = 2,
    max_dismantles: int | None = None,
    turn_seconds: int = _TURN,
) -> Rules:
    return Rules(
        unit=unit,
        min_set_size=min_set_size,
        max_dismantles=max_dismantles,
        turn_seconds=turn_seconds,
    )


# ids: 0 木, 1 木, 2 日, 3 月, 4 亻, 5 女, 6 子, 7 口, 8 目, 9 氵
_TILES = ["木", "木", "日", "月", "亻", "女", "子", "口", "目", "氵"]


def _game(rules: Rules | None = None) -> GameState:
    return start_game(
        rules=rules or _rules(),
        tiles=_TILES,
        hands=[[0, 2, 3, 4], [1, 5, 6, 7]],
        pile=[8, 9],
        now=_T0,
    )


def _conserved(state: GameState) -> None:
    ids = [t for hand in state.hands for t in hand] + list(state.pile)
    ids += [t for tiles in state.table for t in tiles]
    assert sorted(ids) == list(range(len(state.tiles)))


def _play(state: GameState, table: list[list[int]], *, seat: int | None = None) -> GameState:
    outcome = play(
        state,
        _lexicon(),
        seat=state.seat if seat is None else seat,
        base_version=state.version,
        table=table,
        now=_at(5),
    )
    _conserved(outcome.state)
    return outcome.state


class TestStart:
    def test_first_seat_moves_first_with_a_deadline(self) -> None:
        state = _game()
        assert (state.seat, state.turn, state.version, state.table) == (0, 1, 0, ())
        assert state.turn_deadline == _at(_TURN)
        assert state.active
        _conserved(state)

    @pytest.mark.parametrize(
        ("hands", "pile"),
        [
            ([[0, 1, 2, 3, 4, 5, 6, 7, 8, 9]], []),
            ([[0, 2, 3, 4], [1, 5, 6, 7]], [8]),
            ([[0, 2, 3, 4], [1, 5, 6, 7]], [8, 9, 9]),
            ([[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], []], []),
        ],
    )
    def test_rejects_an_undealable_start(self, hands: list[list[int]], pile: list[int]) -> None:
        with pytest.raises(GameConfigInvalid):
            start_game(rules=_rules(), tiles=_TILES, hands=hands, pile=pile, now=_T0)

    @pytest.mark.parametrize(
        ("min_set_size", "max_dismantles", "turn_seconds"),
        [(1, None, 60), (5, None, 60), (3, 0, 60), (3, None, 0), (3, None, 3601)],
    )
    def test_rejects_out_of_range_rules(
        self, min_set_size: int, max_dismantles: int | None, turn_seconds: int
    ) -> None:
        with pytest.raises(GameConfigInvalid):
            _rules(
                min_set_size=min_set_size,
                max_dismantles=max_dismantles,
                turn_seconds=turn_seconds,
            )


class TestPlay:
    def test_a_legal_play_moves_tiles_to_the_table_and_passes_the_turn(self) -> None:
        state = _play(_game(), [[2, 3]])
        assert state.table == ((2, 3),)
        assert state.hands[0] == (0, 4)
        assert (state.seat, state.turn, state.version) == (1, 2, 1)
        assert state.turn_deadline == _at(5 + _TURN)

    def test_the_move_record_names_sets_and_a_count_but_no_rack_tile(self) -> None:
        outcome = play(_game(), _lexicon(), seat=0, base_version=0, table=[[2, 3]], now=_T0)
        move = outcome.move
        assert (move.kind, move.seat, move.turn, move.automatic) == (MoveKind.PLAY, 0, 1, False)
        assert (move.added, move.removed, move.placed) == (((2, 3),), (), 2)

    def test_two_players_clear_their_racks_and_win(self) -> None:
        state = _play(_game(), [[2, 3]])  # seat 0: 明
        state = _play(state, [[2, 3], [5, 6]])  # seat 1: 好
        state = _play(state, [[2, 3], [5, 6], [4, 0]])  # seat 0: 休, rack empty
        assert state.active
        assert state.seat == 1
        state = _play(state, [[2, 3], [5, 6], [4, 0], [1, 7]])  # seat 1: 杏
        assert state.status is GameStatus.FINISHED
        assert state.end_reason is EndReason.ALL_RACKS_EMPTY
        assert state.pile == (8, 9)

    def test_component_sets_are_unordered(self) -> None:
        assert _play(_game(), [[3, 2]]).table == ((2, 3),)

    def test_variant_forms_match_through_an_equivalence_group(self) -> None:
        tiles = ["人", "木", "日", "月", "女", "子"]
        state = start_game(rules=_rules(), tiles=tiles, hands=[[0, 1, 2], [3, 4, 5]], pile=[], now=_T0)
        assert _play(state, [[0, 1]]).table == ((0, 1),)

    def test_character_sets_are_ordered(self) -> None:
        state = start_game(
            rules=_rules(unit=TileUnit.CHARACTER),
            tiles=["光", "明", "天", "空"],
            hands=[[0, 1], [2, 3]],
            pile=[],
            now=_T0,
        )
        assert _play(state, [[0, 1]]).table == ((0, 1),)
        with pytest.raises(InvalidSet):
            _play(state, [[1, 0]])

    @pytest.mark.parametrize(
        ("table", "seat", "version", "error"),
        [
            ([[2, 3]], 0, 7, GameVersionConflict),
            ([[2, 3]], 1, 0, GameNotYourTurn),
            ([[2, 99]], 0, 0, UnknownTile),
            ([[2, 3], [3, 0]], 0, 0, DuplicateTile),
            ([], 0, 0, NoTilePlayed),
            ([[2, 3], [5, 6]], 0, 0, TileNotInRack),
            ([[2, 3], [8, 0]], 0, 0, TileNotInRack),
            ([[0, 2]], 0, 0, InvalidSet),
            ([[2]], 0, 0, SetTooSmall),
        ],
    )
    def test_each_violation_has_its_own_error_and_changes_nothing(
        self, table: list[list[int]], seat: int, version: int, error: type[GameRuleError]
    ) -> None:
        state = _game()
        with pytest.raises(error) as caught:
            play(state, _lexicon(), seat=seat, base_version=version, table=table, now=_T0)
        assert type(caught.value) is error
        assert state == _game()

    def test_codes_are_distinct_per_violation(self) -> None:
        errors = [
            GameVersionConflict, GameNotYourTurn, GameFinished, UnknownTile, DuplicateTile,
            TableTileRemoved, NoTilePlayed, TileNotInRack, SetTooSmall, SetTooLarge, InvalidSet,
            DismantleLimitExceeded,
        ]  # fmt: skip
        assert len({e.code for e in errors}) == len(errors)

    def test_a_rejected_set_is_identified_by_index(self) -> None:
        with pytest.raises(SetTooSmall) as small:
            _play(_game(), [[2, 3], [0]])
        assert small.value.set_index == 1
        with pytest.raises(InvalidSet) as invalid:
            _play(_game(), [[0, 2], [4]])
        assert invalid.value.set_index == 0

    def test_removing_a_table_tile_is_rejected(self) -> None:
        state = _play(_game(), [[2, 3]])
        with pytest.raises(TableTileRemoved):
            _play(state, [[5, 6]])

    def test_a_proposal_that_adds_nothing_is_rejected(self) -> None:
        state = _play(_game(), [[2, 3]])
        with pytest.raises(NoTilePlayed):
            _play(state, [[2, 3]])

    def test_a_set_above_the_cap_is_rejected_before_the_lexicon_is_asked(self) -> None:
        state = start_game(
            rules=_rules(),
            tiles=["木"] * 7 + ["日", "月"],
            hands=[list(range(7)), [7, 8]],
            pile=[],
            now=_T0,
        )
        with pytest.raises(SetTooLarge):
            _play(state, [list(range(7))])

    def test_the_minimum_set_size_is_configurable(self) -> None:
        state = _game(_rules(min_set_size=3))
        with pytest.raises(SetTooSmall):
            _play(state, [[2, 3]])


class TestDismantling:
    # ids: 0 木 on the table with 亻 as 休; the player holds 木 (1) and 口 (3).
    def _state(self, *, max_dismantles: int | None = None) -> GameState:
        state = start_game(
            rules=_rules(max_dismantles=max_dismantles),
            tiles=["木", "木", "亻", "口", "女", "子"],
            hands=[[1, 3], [4, 5]],
            pile=[0, 2],
            now=_T0,
        )
        return replace(state, table=((0, 2),), pile=())

    def test_rebuilding_a_set_counts_one_dismantle_and_logs_it(self) -> None:
        state = self._state(max_dismantles=1)
        outcome = play(state, _lexicon(), seat=0, base_version=0, table=[[2, 1], [0, 3]], now=_T0)
        _conserved(outcome.state)
        assert outcome.state.dismantles_used == 1
        assert outcome.move.removed == ((0, 2),)
        assert outcome.move.added == ((0, 3), (1, 2))

    def test_the_limit_spans_the_round(self) -> None:
        state = replace(self._state(max_dismantles=1), dismantles_used=1)
        with pytest.raises(DismantleLimitExceeded):
            play(state, _lexicon(), seat=0, base_version=0, table=[[2, 1], [0, 3]], now=_T0)

    def test_no_limit_when_unset(self) -> None:
        state = replace(self._state(), dismantles_used=50)
        outcome = play(state, _lexicon(), seat=0, base_version=0, table=[[2, 1], [0, 3]], now=_T0)
        assert outcome.state.dismantles_used == 51

    def test_reordering_a_component_set_is_not_a_dismantle(self) -> None:
        state = self._state(max_dismantles=1)
        outcome = play(state, _lexicon(), seat=0, base_version=0, table=[[2, 0], [1, 3]], now=_T0)
        assert outcome.state.dismantles_used == 0
        assert outcome.move.removed == ()


class TestDraw:
    def test_draw_takes_the_top_tile_and_ends_the_turn(self) -> None:
        outcome = draw(_game(), seat=0, base_version=0, now=_T0)
        state = outcome.state
        assert state.hands[0] == (0, 2, 3, 4, 8)
        assert state.pile == (9,)
        assert (state.seat, state.turn, state.version) == (1, 2, 1)
        assert (outcome.move.kind, outcome.move.automatic) == (MoveKind.DRAW, False)
        assert outcome.move.added == ()
        assert outcome.move.placed == 0
        _conserved(state)

    def test_draw_is_checked_like_a_play(self) -> None:
        with pytest.raises(GameNotYourTurn):
            draw(_game(), seat=1, base_version=0, now=_T0)
        with pytest.raises(GameVersionConflict):
            draw(_game(), seat=0, base_version=3, now=_T0)

    def test_draw_on_an_empty_pile_is_a_pass(self) -> None:
        state = replace(_game(), pile=(), hands=((0, 2, 3, 4, 8, 9), (1, 5, 6, 7)))
        outcome = draw(state, seat=0, base_version=0, now=_T0)
        assert outcome.move.kind is MoveKind.PASS
        assert outcome.state.passes_in_row == 1
        assert outcome.state.active

    def test_every_holder_passing_in_a_row_stalls_the_game(self) -> None:
        state = replace(_game(), pile=(), hands=((0, 2, 3, 4, 8, 9), (1, 5, 6, 7)))
        state = draw(state, seat=0, base_version=0, now=_T0).state
        state = draw(state, seat=1, base_version=1, now=_T0).state
        assert state.status is GameStatus.FINISHED
        assert state.end_reason is EndReason.STALLED

    def test_a_play_between_passes_resets_the_streak(self) -> None:
        state = replace(_game(), pile=(), hands=((0, 2, 3, 4, 8, 9), (1, 5, 6, 7)))
        state = draw(state, seat=0, base_version=0, now=_T0).state
        state = _play(state, [[5, 6]])
        state = draw(state, seat=0, base_version=state.version, now=_T0).state
        assert state.active
        assert state.passes_in_row == 1

    def test_a_seat_with_no_tiles_is_not_counted_as_a_holder(self) -> None:
        state = replace(_game(), pile=(), hands=((0, 2, 3, 4, 8, 9), (), (1, 5, 6, 7)), seat=0)
        state = draw(state, seat=0, base_version=0, now=_T0).state
        assert state.seat == 2
        state = draw(state, seat=2, base_version=1, now=_T0).state
        assert state.end_reason is EndReason.STALLED


class TestTurnOrder:
    def test_emptied_racks_are_skipped(self) -> None:
        state = start_game(
            rules=_rules(),
            tiles=["日", "月", "木", "木", "女", "子", "亻", "口"],
            hands=[[0, 1], [2, 3], [4, 5]],
            pile=[6, 7],
            now=_T0,
        )
        state = _play(state, [[0, 1]])  # seat 0 empties their rack
        state = draw(state, seat=1, base_version=state.version, now=_T0).state
        state = draw(state, seat=2, base_version=state.version, now=_T0).state
        assert (state.seat, state.turn) == (1, 4)


class TestExpiry:
    def test_a_live_turn_is_left_alone(self) -> None:
        state, moves = expire_turns(_game(), now=_at(_TURN - 1))
        assert state == _game()
        assert moves == ()

    def test_the_deadline_itself_counts_as_expired(self) -> None:
        state, moves = expire_turns(_game(), now=_at(_TURN))
        assert len(moves) == 1
        assert state.seat == 1

    def test_an_expired_turn_becomes_an_automatic_draw_timed_from_its_deadline(self) -> None:
        state, moves = expire_turns(_game(), now=_at(_TURN + 7))
        assert [(m.kind, m.automatic, m.seat) for m in moves] == [(MoveKind.DRAW, True, 0)]
        assert state.turn_deadline == _at(2 * _TURN)
        _conserved(state)

    def test_several_missed_turns_resolve_in_order(self) -> None:
        state, moves = expire_turns(_game(), now=_at(3 * _TURN + 5))
        assert [(m.kind, m.seat) for m in moves] == [
            (MoveKind.DRAW, 0),
            (MoveKind.DRAW, 1),
            (MoveKind.PASS, 0),
        ]
        assert all(m.automatic for m in moves)
        assert state.turn_deadline == _at(4 * _TURN)

    def test_a_long_idle_game_runs_out_and_stalls(self) -> None:
        state, moves = expire_turns(_game(), now=_at(100_000))
        assert state.end_reason is EndReason.STALLED
        assert len(moves) < 20
        _conserved(state)

    def test_a_finished_game_does_not_expire(self) -> None:
        done = finish(_game(), EndReason.TIME_UP)
        state, moves = expire_turns(done, now=_at(100_000))
        assert state is done
        assert moves == ()


class TestFinish:
    def test_time_up_ends_the_game_and_bumps_the_version(self) -> None:
        state = finish(_game(), EndReason.TIME_UP)
        assert (state.status, state.end_reason, state.version) == (
            GameStatus.FINISHED,
            EndReason.TIME_UP,
            1,
        )

    def test_finishing_twice_keeps_the_first_reason(self) -> None:
        once = finish(_game(), EndReason.TIME_UP)
        assert finish(once, EndReason.STALLED) is once

    def test_nothing_is_accepted_after_the_end(self) -> None:
        done = finish(_game(), EndReason.TIME_UP)
        with pytest.raises(GameFinished):
            play(done, _lexicon(), seat=0, base_version=1, table=[[2, 3]], now=_T0)
        with pytest.raises(GameFinished):
            draw(done, seat=0, base_version=1, now=_T0)
