"""Chinese Rummy phase 2 rules: per-turn limit, penalty draw, deals and the solver.

AC-1, AC-2 (domain half), AC-3 and AC-5 of
docs/tasks/2026-12-20-chinese-rummy-phase2-rules-and-board. The solver is checked
against an independent brute force that drives the real engine over tile ids, so a
mistake in the solver's value-level shortcuts cannot also hide in its oracle.
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import replace
from itertools import combinations
from pathlib import Path
from typing import Any

import pytest
import typer
from typer.testing import CliRunner

from contexts.activities.domain.game import (
    GameState,
    LexiconEntry,
    MoveKind,
    PackLexicon,
    Rules,
    TileUnit,
    generate_deal,
    parse_game_config,
    play,
    public_rules,
    start_game,
)
from contexts.activities.domain.game.deals import (
    DealRules,
    deal_rules_of,
    deal_set_to_dict,
    parse_deal_set,
    select_deal,
)
from contexts.activities.domain.game.engine import PENALISED_RULE_ERRORS, draw, penalty_draw
from contexts.activities.domain.game.errors import (
    DealMismatch,
    DealSetInvalid,
    DealUnavailable,
    DismantleLimitExceeded,
    GameConfigInvalid,
    GameNotYourTurn,
    GameRuleError,
    GameVersionConflict,
    InvalidSet,
    NoTilePlayed,
    SetTooLarge,
    SetTooSmall,
    TileNotInRack,
)
from contexts.activities.domain.game.solver import SolveResult, solve
from contexts.activities.infrastructure.lexicon_pack import load_lexicon_pack
from smap.lexicon import build
from smap.lexicon.__main__ import app

_T0 = dt.datetime(2026, 12, 20, 9, 0, tzinfo=dt.UTC)


def _lexicon() -> PackLexicon:
    component = {
        "林": ("木", "木"),
        "明": ("日", "月"),
        "休": ("亻", "木"),
        "好": ("女", "子"),
        "杏": ("木", "口"),
        "相": ("木", "目"),
        "森": ("木", "木", "木"),
        "沐": ("氵", "木"),
        "如": ("女", "口"),
    }
    character = {"光明": ("光", "明"), "明天": ("明", "天"), "天空": ("天", "空")}
    return PackLexicon(
        version="test",
        entries={
            TileUnit.COMPONENT: [LexiconEntry(t, p) for t, p in component.items()],
            TileUnit.CHARACTER: [LexiconEntry(t, p) for t, p in character.items()],
        },
        equivalents=[["亻", "人"]],
    )


def _rules(*, per_turn: int | None = None, game_wide: int | None = None) -> Rules:
    return Rules(
        unit=TileUnit.COMPONENT,
        min_set_size=2,
        max_dismantles=game_wide,
        turn_seconds=60,
        max_dismantles_per_turn=per_turn,
    )


# ids: 0 木, 1 木, 2 亻, 3 口, 4 木, 5 目, 6 女, 7 子
_TILES = ["木", "木", "亻", "口", "木", "目", "女", "子"]


def _game(rules: Rules, hands: list[list[int]], pile: list[int]) -> GameState:
    used = [t for hand in hands for t in hand] + pile
    return start_game(rules=rules, tiles=_TILES[: max(used) + 1], hands=hands, pile=pile, now=_T0)


def _play(state: GameState, table: list[list[int]]) -> GameState:
    return play(state, _lexicon(), seat=state.seat, base_version=state.version, table=table, now=_T0).state


class TestPerTurnLimit:
    def _table_of_two(self, rules: Rules) -> GameState:
        # Seat 0 lays 林 (0,1) and 相 (4,5), seat 1 lays 好, and seat 0 holds 亻 and 口.
        state = _game(rules, [[0, 1, 2, 3, 4, 5], [6, 7]], [])
        state = _play(state, [[0, 1], [4, 5]])
        return _play(state, [[0, 1], [4, 5], [6, 7]])

    def test_a_play_taking_apart_more_sets_than_one_turn_allows_is_refused(self) -> None:
        state = self._table_of_two(_rules(per_turn=1))
        # Seat 0 holds 亻: rebuilding both 林 and 相 into 休 and a rest is two sets apart.
        with pytest.raises(DismantleLimitExceeded):
            _play(state, [[2, 4], [3, 0], [1, 5], [6, 7]])

    def test_the_limit_is_per_turn_and_not_spent_across_turns(self) -> None:
        tiles = ["木", "木", "口", "木", "亻", "木"]
        state = start_game(
            rules=_rules(per_turn=1), tiles=tiles, hands=[[0, 1, 4, 5], [2, 3]], pile=[], now=_T0
        )
        state = _play(state, [[0, 1]])
        # Seat 1 turns 林 into 杏 and a new 林: one set taken apart.
        state = _play(state, [[0, 2], [1, 3]])
        # Seat 0 does the same to the new 林 a turn later, which a round-wide limit
        # of one would refuse.
        state = _play(state, [[0, 2], [4, 1], [3, 5]])
        assert state.dismantles_used == 2
        assert all(not hand for hand in state.hands)

    def test_both_limits_apply_together(self) -> None:
        state = self._table_of_two(_rules(per_turn=2, game_wide=1))
        with pytest.raises(DismantleLimitExceeded):
            _play(state, [[2, 4], [3, 0], [1, 5], [6, 7]])

    def test_zero_per_turn_forbids_any_set_taken_apart(self) -> None:
        state = _game(_rules(per_turn=0), [[0, 1, 2, 3], [4, 5, 6, 7]], [])
        state = _play(state, [[0, 1]])
        state = _play(state, [[0, 1], [6, 7]])
        with pytest.raises(DismantleLimitExceeded):
            _play(state, [[0, 2], [1, 3], [6, 7]])

    def test_a_negative_per_turn_limit_is_refused(self) -> None:
        with pytest.raises(GameConfigInvalid):
            _rules(per_turn=-1)


class TestPenaltyDraw:
    def test_it_draws_ends_the_turn_and_is_marked(self) -> None:
        state = _game(_rules(), [[0, 1], [2, 3]], [4])
        outcome = penalty_draw(state, seat=0, base_version=0, now=_T0)
        assert outcome.move.kind is MoveKind.DRAW
        assert outcome.move.penalty is True
        assert not outcome.move.automatic
        assert outcome.state.hands[0] == (0, 1, 4)
        assert outcome.state.seat == 1
        assert outcome.state.version == 1

    def test_an_ordinary_draw_is_not_marked(self) -> None:
        state = _game(_rules(), [[0, 1], [2, 3]], [4])
        assert draw(state, seat=0, base_version=0, now=_T0).move.penalty is False

    def test_on_an_empty_pile_it_is_a_marked_pass(self) -> None:
        state = _game(_rules(), [[0, 1], [2, 3]], [])
        outcome = penalty_draw(state, seat=0, base_version=0, now=_T0)
        assert (outcome.move.kind, outcome.move.penalty) == (MoveKind.PASS, True)

    def test_it_is_guarded_like_a_draw(self) -> None:
        state = _game(_rules(), [[0, 1], [2, 3]], [4])
        with pytest.raises(GameNotYourTurn):
            penalty_draw(state, seat=1, base_version=0, now=_T0)
        with pytest.raises(GameVersionConflict):
            penalty_draw(state, seat=0, base_version=3, now=_T0)

    def test_only_rules_of_the_game_are_penalised(self) -> None:
        assert set(PENALISED_RULE_ERRORS) == {InvalidSet, SetTooSmall, SetTooLarge, DismantleLimitExceeded}
        for protocol in (GameVersionConflict, GameNotYourTurn, TileNotInRack, NoTilePlayed):
            assert not issubclass(protocol, PENALISED_RULE_ERRORS)
        assert all(issubclass(e, GameRuleError) for e in PENALISED_RULE_ERRORS)


_CONFIG = {"unit": "component", "min_set_size": 2, "turn_seconds": 180, "lexicon": "components"}


class TestConfig:
    def test_per_turn_limit_and_deal_are_read(self) -> None:
        config = parse_game_config(
            {**_CONFIG, "max_dismantles_per_turn": 2, "deal_set": "rummy-c", "deal": "c01"}
        )
        assert config.max_dismantles_per_turn == 2
        assert (config.deal_set, config.deal) == ("rummy-c", "c01")
        assert config.rules().max_dismantles_per_turn == 2
        assert parse_game_config(config.to_dict()) == config

    def test_absent_keys_keep_older_configs_meaning(self) -> None:
        config = parse_game_config({**_CONFIG, "max_dismantles": 2})
        assert (config.max_dismantles, config.max_dismantles_per_turn, config.deal) == (2, None, None)

    @pytest.mark.parametrize(
        "extra",
        [
            {"max_dismantles_per_turn": 0},
            {"max_dismantles_per_turn": True},
            {"deal_set": "rummy-c"},
            {"deal": "c01"},
            {"deal_set": "bad key", "deal": "c01"},
            {"deal_set": "ok", "deal": 3},
        ],
    )
    def test_bad_values_are_refused(self, extra: dict[str, Any]) -> None:
        with pytest.raises(GameConfigInvalid):
            parse_game_config({**_CONFIG, **extra})

    def test_participants_see_the_per_turn_limit(self) -> None:
        rules = public_rules({**_CONFIG, "max_dismantles_per_turn": 2, "deal_set": "x", "deal": "y"})
        assert rules is not None
        assert rules["max_dismantles_per_turn"] == 2
        assert "deal" not in rules
        assert "deal_set" not in rules


_VERIFIED: dict[str, Any] = {
    "solver": 1,
    "with_rearranging": "winnable",
    "without_rearranging": "not_winnable",
}
_UNKEPT: dict[str, Any] = {**_VERIFIED, "without_rearranging": "unknown"}


def _deal_set(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "format": 1,
        "version": "deals-abc",
        "lexicon": "components",
        "lexicon_version": "components-123",
        "rules": {"unit": "component", "min_set_size": 2, "max_dismantles_per_turn": 2},
        "deals": [
            {"id": "c01", "racks": [["木", "木"], ["亻", "口"]], "pile": ["目"], "verification": _VERIFIED},
            {"id": "c02", "racks": [["木"], ["亻"], ["口"]], "pile": [], "verification": _VERIFIED},
        ],
    }
    data.update(overrides)
    return data


class TestDealSets:
    def test_a_valid_set_round_trips(self) -> None:
        parsed = parse_deal_set(_deal_set())
        assert [d.id for d in parsed.deals] == ["c01", "c02"]
        assert parse_deal_set(deal_set_to_dict(parsed)) == parsed

    def test_tile_ids_follow_racks_then_pile(self) -> None:
        spec = parse_deal_set(_deal_set()).deals[0]
        deal = spec.to_deal()
        assert deal.tiles == ("木", "木", "亻", "口", "目")
        assert deal.hands == ((0, 1), (2, 3))
        assert deal.pile == (4,)
        assert spec.seats == 2

    @pytest.mark.parametrize(
        "broken",
        [
            {"format": 2},
            {"version": ""},
            {"lexicon": "no/slash"},
            {"rules": {"unit": "component", "min_set_size": 2}},
            {"rules": {"unit": "glyph", "min_set_size": 2, "max_dismantles_per_turn": 2}},
            {"deals": []},
            {"deals": [{"id": "a", "racks": [["木"]], "pile": []}]},
            {"deals": [{"id": "a", "racks": [["木"], []], "pile": []}]},
            {"deals": [{"id": "a", "racks": [["木"], ["木"]], "pile": [""]}]},
            {"deals": [{"id": "a", "racks": [["木"], ["木木木木木木木木木"]], "pile": []}]},
            {
                "deals": [
                    {"id": "a", "racks": [["木"], ["木"]], "pile": [], "verification": _VERIFIED},
                    {"id": "a", "racks": [["木"], ["木"]], "pile": [], "verification": _VERIFIED},
                ]
            },
            {"deals": [{"id": "a", "racks": [["木"] * 150, ["木"] * 51], "pile": []}]},
            {"format": True},
            {"rules": {"unit": "component", "min_set_size": 1, "max_dismantles_per_turn": 2}},
            {"rules": {"unit": "component", "min_set_size": 2, "max_dismantles_per_turn": -5}},
            {"rules": {"unit": "component", "min_set_size": 2, "max_dismantles_per_turn": 0}},
            # A deal never put through the solver, or one it did not keep.
            {"deals": [{"id": "a", "racks": [["木"], ["木"]], "pile": []}]},
            {"deals": [{"id": "a", "racks": [["木"], ["木"]], "pile": [], "verification": {}}]},
            {
                "deals": [
                    {
                        "id": "a",
                        "racks": [["木"], ["木"]],
                        "pile": [],
                        "verification": _UNKEPT,
                    }
                ]
            },
        ],
    )
    def test_a_malformed_set_is_refused(self, broken: dict[str, Any]) -> None:
        with pytest.raises(DealSetInvalid):
            parse_deal_set(_deal_set(**broken))

    def _select(self, *, seats: int = 2, lexicon_version: str = "components-123", **config: Any) -> Any:
        parsed = parse_deal_set(_deal_set())
        game_config = parse_game_config(
            {**_CONFIG, "max_dismantles_per_turn": 2, "deal_set": "rummy", "deal": "c01", **config}
        )
        return select_deal(parsed, config=game_config, lexicon_version=lexicon_version, seats=seats)

    def test_the_named_deal_is_selected(self) -> None:
        assert self._select().id == "c01"

    def test_a_missing_deal_is_unavailable(self) -> None:
        with pytest.raises(DealUnavailable):
            self._select(deal="c99")

    def test_another_pack_version_is_a_mismatch(self) -> None:
        with pytest.raises(DealMismatch):
            self._select(lexicon_version="components-999")

    def test_other_rules_are_a_mismatch(self) -> None:
        with pytest.raises(DealMismatch):
            self._select(max_dismantles_per_turn=1)

    def test_a_round_wide_limit_is_a_mismatch(self) -> None:
        parsed = parse_deal_set(_deal_set())
        # parse_game_config refuses this pairing; select_deal still guards a config built otherwise.
        config = replace(
            parse_game_config({**_CONFIG, "max_dismantles_per_turn": 2, "deal_set": "rummy", "deal": "c01"}),
            max_dismantles=3,
        )
        with pytest.raises(DealMismatch):
            select_deal(parsed, config=config, lexicon_version="components-123", seats=2)

    def test_a_type_with_a_deal_cannot_also_limit_the_whole_round(self) -> None:
        with pytest.raises(GameConfigInvalid):
            parse_game_config({**_CONFIG, "max_dismantles": 3, "deal_set": "rummy", "deal": "c01"})

    def test_another_roster_size_is_refused_and_says_how_many(self) -> None:
        with pytest.raises(DealMismatch) as caught:
            self._select(seats=3)
        assert caught.value.seats_required == 2

    def test_rules_of_a_config(self) -> None:
        config = parse_game_config({**_CONFIG, "max_dismantles_per_turn": 2})
        assert deal_rules_of(config) == DealRules(TileUnit.COMPONENT, 2, 2)


def _verdict(
    racks: list[list[str]], pile: list[str], per_turn: int | None, unit: TileUnit = TileUnit.COMPONENT
) -> SolveResult:
    return solve(
        _lexicon(), unit=unit, min_set_size=2, max_dismantles_per_turn=per_turn, racks=racks, pile=pile
    ).result


class TestSolver:
    def test_a_deal_that_needs_a_set_taken_apart(self) -> None:
        # Seat 0 can only lay 林; seat 1 can only finish by turning it into 休 and 杏.
        racks = [["木", "木"], ["亻", "口"]]
        assert _verdict(racks, [], 1) is SolveResult.WINNABLE
        assert _verdict(racks, [], 0) is SolveResult.NOT_WINNABLE

    def test_a_deal_nobody_can_win(self) -> None:
        # 子 pairs only with 女, and the only 女 is spent on nothing else: 女 口 is 如,
        # but then 子 is left with no partner anywhere.
        assert _verdict([["木", "木"], ["女", "口", "子"]], [], None) is SolveResult.NOT_WINNABLE

    def test_drawing_can_be_what_wins(self) -> None:
        assert _verdict([["木"], ["女"]], ["木", "子"], 0) is SolveResult.WINNABLE

    def test_words_need_only_their_characters(self) -> None:
        verdict = _verdict([["明", "光"], ["天", "空"]], [], 0, TileUnit.CHARACTER)
        assert verdict is SolveResult.WINNABLE

    def test_an_exhausted_budget_is_unknown(self) -> None:
        verdict = solve(
            _lexicon(),
            unit=TileUnit.COMPONENT,
            min_set_size=2,
            max_dismantles_per_turn=None,
            racks=[["木", "木"], ["亻", "口"]],
            pile=[],
            budget=1,
        )
        assert verdict.result is SolveResult.UNKNOWN

    @pytest.mark.parametrize("seed", range(40))
    @pytest.mark.parametrize("per_turn", [0, 1, None])
    def test_it_agrees_with_a_brute_force_over_the_engine(self, seed: int, per_turn: int | None) -> None:
        lexicon = _lexicon()
        rules = _rules(per_turn=per_turn)
        deal = generate_deal(lexicon, rules, seats=2, rack_size=2 + seed % 2, pile_size=seed % 3, seed=seed)
        racks = [[deal.tiles[t] for t in hand] for hand in deal.hands]
        pile = [deal.tiles[t] for t in deal.pile]
        expected = _brute_force(lexicon, rules, deal.tiles, deal.hands, deal.pile)
        got = _verdict(racks, pile, per_turn)
        assert got is (SolveResult.WINNABLE if expected else SolveResult.NOT_WINNABLE)


def _brute_force(
    lexicon: PackLexicon,
    rules: Rules,
    tiles: tuple[str, ...],
    hands: tuple[tuple[int, ...], ...],
    pile: tuple[int, ...],
) -> bool:
    """Every legal move the engine accepts, tried exhaustively over tile ids."""
    start = start_game(rules=rules, tiles=tiles, hands=hands, pile=pile, now=_T0)
    seen: dict[tuple[Any, ...], bool] = {}

    def partitions(ids: list[int]) -> list[list[list[int]]]:
        if not ids:
            return [[]]
        first, rest = ids[0], ids[1:]
        out: list[list[list[int]]] = []
        for size in range(1, len(rest) + 1):
            for others in combinations(rest, size):
                block = [first, *others]
                if lexicon.forms(rules.unit, [tiles[t] for t in block]):
                    remaining = [t for t in rest if t not in others]
                    out.extend([block, *tail] for tail in partitions(remaining))
        return out

    def wins(state: GameState) -> bool:
        if not state.active:
            return all(not hand for hand in state.hands)
        key = (state.table, state.hands, len(state.pile), state.seat, state.passes_in_row)
        if key in seen:
            return seen[key]
        seen[key] = False
        on_table = [t for s in state.table for t in s]
        rack = list(state.hands[state.seat])
        result = False
        for count in range(1, len(rack) + 1):
            for placed in combinations(rack, count):
                for table in partitions(sorted(on_table + list(placed))):
                    try:
                        nxt = play(
                            state, lexicon, seat=state.seat, base_version=state.version, table=table, now=_T0
                        ).state
                    except GameRuleError:
                        continue
                    if wins(nxt):
                        result = True
                        break
                if result:
                    break
            if result:
                break
        if not result:
            result = wins(draw(state, seat=state.seat, base_version=state.version, now=_T0).state)
        seen[key] = result
        return result

    return wins(start)


class TestDealsCommand:
    """`python -m smap.lexicon deals`: what it writes is what the server reads (AC-3)."""

    def _pack_dir(self, tmp_path: Path) -> Path:
        component = [
            {"text": t, "parts": list(p)}
            for t, p in {
                "林": "木木",
                "休": "亻木",
                "杏": "木口",
                "相": "木目",
                "明": "日月",
                "好": "女子",
                "如": "女口",
                "沐": "氵木",
                "李": "木子",
                "呆": "口木",
            }.items()
        ]
        pack = build.make_pack("components", component=component)
        (tmp_path / "components.json").write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")
        return tmp_path

    def _generate(self, lexicon_dir: Path, *extra: str, standalone_mode: bool = True) -> Any:
        return CliRunner().invoke(
            app,
            standalone_mode=standalone_mode,
            args=[
                "deals",
                "generate",
                "--lexicon-dir",
                str(lexicon_dir),
                "--lexicon",
                "components",
                "--key",
                "rummy-c",
                "--seats",
                "2",
                "--rack-size",
                "3",
                "--pile-size",
                "2",
                "--tries",
                "60",
                "--count",
                "3",
                *extra,
            ],
        )

    def test_generated_deals_load_and_each_one_holds_its_verdicts(self, tmp_path: Path) -> None:
        lexicon_dir = self._pack_dir(tmp_path)
        result = self._generate(lexicon_dir)
        assert result.exit_code == 0, result.output
        data = json.loads((lexicon_dir / "deals" / "rummy-c.json").read_text(encoding="utf-8"))
        deal_set = parse_deal_set(data)
        pack = load_lexicon_pack(lexicon_dir, "components")
        assert deal_set.lexicon_version == pack.version
        assert deal_set.deals
        for spec in deal_set.deals:
            racks = [list(r) for r in spec.racks]
            assert (
                solve(
                    pack,
                    unit=TileUnit.COMPONENT,
                    min_set_size=2,
                    max_dismantles_per_turn=2,
                    racks=racks,
                    pile=list(spec.pile),
                ).result
                is SolveResult.WINNABLE
            )
            assert (
                solve(
                    pack,
                    unit=TileUnit.COMPONENT,
                    min_set_size=2,
                    max_dismantles_per_turn=0,
                    racks=racks,
                    pile=list(spec.pile),
                ).result
                is SolveResult.NOT_WINNABLE
            )

    def test_an_existing_set_is_kept_unless_replacing_is_asked_for(self, tmp_path: Path) -> None:
        lexicon_dir = self._pack_dir(tmp_path)
        assert self._generate(lexicon_dir).exit_code == 0
        target = lexicon_dir / "deals" / "rummy-c.json"
        before = target.read_bytes()

        again = self._generate(lexicon_dir, "--pile-size", "3")
        assert again.exit_code == 1
        assert "--replace" in again.output
        assert target.read_bytes() == before

        assert self._generate(lexicon_dir, "--first-seed", "7", "--replace").exit_code == 0
        assert target.read_bytes() != before

    def test_a_missing_pack_or_a_bad_unit_is_reported_not_raised(self, tmp_path: Path) -> None:
        empty = tmp_path / "empty"
        empty.mkdir()
        missing = self._generate(empty)
        assert missing.exit_code == 1
        assert missing.exception is None or isinstance(missing.exception, SystemExit)
        assert "lexicon components" in missing.output

        # Without standalone mode the usage error surfaces as itself, not as rich-rendered text.
        bad_unit = self._generate(self._pack_dir(tmp_path), "--unit", "glyph", standalone_mode=False)
        assert isinstance(bad_unit.exception, typer.BadParameter)
        assert bad_unit.exception.param_hint == "--unit"

    def test_ids_too_long_are_refused_before_any_solving(self, tmp_path: Path) -> None:
        lexicon_dir = self._pack_dir(tmp_path)
        result = CliRunner().invoke(
            app,
            [
                "deals",
                "generate",
                "--lexicon-dir",
                str(lexicon_dir),
                "--lexicon",
                "components",
                "--key",
                "k" * 40,
                "--first-seed",
                str(10**25),
            ],
            standalone_mode=False,
        )
        assert isinstance(result.exception, typer.BadParameter)
        assert "64 characters" in result.exception.message
        assert not (lexicon_dir / "deals").exists()

    def test_verify_passes_then_fails_once_the_pack_changes(self, tmp_path: Path) -> None:
        lexicon_dir = self._pack_dir(tmp_path)
        assert self._generate(lexicon_dir).exit_code == 0
        verify = ["deals", "verify", "--lexicon-dir", str(lexicon_dir), "--key", "rummy-c"]
        assert CliRunner().invoke(app, verify).exit_code == 0
        pack_path = lexicon_dir / "components.json"
        pack = json.loads(pack_path.read_text(encoding="utf-8"))
        pack["version"] = "components-other"
        pack_path.write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")
        result = CliRunner().invoke(app, verify)
        assert result.exit_code == 1
        assert "components-other" in result.output

    def test_nothing_is_written_when_no_deal_is_kept(self, tmp_path: Path) -> None:
        lexicon_dir = self._pack_dir(tmp_path)
        result = self._generate(lexicon_dir, "--tries", "1", "--budget", "1")
        assert result.exit_code == 1
        assert not (lexicon_dir / "deals").exists()

    def test_verify_reports_a_missing_set_without_a_traceback(self, tmp_path: Path) -> None:
        lexicon_dir = self._pack_dir(tmp_path)
        result = CliRunner().invoke(
            app, ["deals", "verify", "--lexicon-dir", str(lexicon_dir), "--key", "absent"]
        )
        assert result.exit_code == 1
        assert result.exception is None or isinstance(result.exception, SystemExit)
        assert "not available" in result.output

    @pytest.mark.parametrize(("option", "value"), [("--min-set-size", "5"), ("--rack-size", "2")])
    def test_options_outside_the_game_limits_are_refused_up_front(
        self, tmp_path: Path, option: str, value: str
    ) -> None:
        result = self._generate(self._pack_dir(tmp_path), option, value)
        assert result.exit_code == 2, result.output
        assert not (tmp_path / "deals").exists()

    def test_a_key_that_could_leave_the_directory_is_refused(self, tmp_path: Path) -> None:
        lexicon_dir = self._pack_dir(tmp_path)
        result = CliRunner().invoke(
            app, ["deals", "verify", "--lexicon-dir", str(lexicon_dir), "--key", "../escape"]
        )
        assert result.exit_code != 0
