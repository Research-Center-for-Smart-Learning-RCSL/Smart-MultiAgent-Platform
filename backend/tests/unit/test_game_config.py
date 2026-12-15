"""``game_config`` parsing and the individual-type rule ([R30.50]).

AC-4 of docs/tasks/2026-12-14-chinese-rummy-activity.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

import pytest

from contexts.activities.domain.game import TileUnit, parse_game_config
from contexts.activities.domain.game.errors import GameConfigInvalid
from contexts.activities.domain.group_consent import is_individual_type
from contexts.activities.domain.models import ActivityType, ValidatorKind

_MINIMAL: dict[str, Any] = {
    "unit": "component",
    "min_set_size": 3,
    "turn_seconds": 90,
    "lexicon": "chinese-parts",
}


def _type(**over: Any) -> ActivityType:
    base: dict[str, Any] = {
        "id": uuid.uuid4(),
        "project_id": uuid.uuid4(),
        "key": "rummy",
        "name": "Rummy",
        "payload_schema": {},
        "validator_kind": ValidatorKind.WEBHOOK,
        "validator_config": {},
        "retention_days": None,
        "version": 1,
        "created_at": dt.datetime(2026, 12, 14, tzinfo=dt.UTC),
    }
    base.update(over)
    return ActivityType(**base)


class TestParse:
    def test_defaults_are_written_down(self) -> None:
        config = parse_game_config(_MINIMAL)
        assert config.unit is TileUnit.COMPONENT
        assert (config.rack_size, config.pile_size, config.max_dismantles) == (8, 6, None)
        assert config.to_dict() == {
            "unit": "component",
            "min_set_size": 3,
            "max_dismantles": None,
            "turn_seconds": 90,
            "rack_size": 8,
            "pile_size": 6,
            "lexicon": "chinese-parts",
        }

    def test_the_stored_form_reparses_to_itself(self) -> None:
        once = parse_game_config({**_MINIMAL, "max_dismantles": 2, "rack_size": 5}).to_dict()
        assert parse_game_config(once).to_dict() == once

    def test_rules_carry_the_constraints(self) -> None:
        rules = parse_game_config({**_MINIMAL, "unit": "character", "max_dismantles": 2}).rules()
        assert (rules.unit, rules.min_set_size, rules.max_dismantles, rules.turn_seconds) == (
            TileUnit.CHARACTER,
            3,
            2,
            90,
        )

    @pytest.mark.parametrize(
        "raw",
        [
            None,
            [],
            "component",
            {},
            {**_MINIMAL, "extra": 1},
            {**_MINIMAL, "unit": "word"},
            {**_MINIMAL, "unit": None},
            {**_MINIMAL, "min_set_size": 1},
            {**_MINIMAL, "min_set_size": 5},
            {**_MINIMAL, "min_set_size": True},
            {**_MINIMAL, "min_set_size": 3.0},
            {**_MINIMAL, "min_set_size": "3"},
            {**_MINIMAL, "turn_seconds": 9},
            {**_MINIMAL, "turn_seconds": 901},
            {**_MINIMAL, "max_dismantles": 0},
            {**_MINIMAL, "max_dismantles": 100},
            {**_MINIMAL, "rack_size": 2},
            {**_MINIMAL, "rack_size": 13},
            {**_MINIMAL, "pile_size": -1},
            {**_MINIMAL, "pile_size": 61},
            {**_MINIMAL, "lexicon": ""},
            {**_MINIMAL, "lexicon": "../etc/passwd"},
            {**_MINIMAL, "lexicon": "a" * 65},
            {**_MINIMAL, "lexicon": 7},
        ],
    )
    def test_refuses_what_it_cannot_run(self, raw: object) -> None:
        with pytest.raises(GameConfigInvalid):
            parse_game_config(raw)

    @pytest.mark.parametrize("missing", ["unit", "min_set_size", "turn_seconds", "lexicon"])
    def test_a_required_key_cannot_be_left_out(self, missing: str) -> None:
        raw = {k: v for k, v in _MINIMAL.items() if k != missing}
        with pytest.raises(GameConfigInvalid, match=missing):
            parse_game_config(raw)

    def test_an_explicit_null_limit_means_no_limit(self) -> None:
        assert parse_game_config({**_MINIMAL, "max_dismantles": None}).max_dismantles is None


class TestIndividualType:
    def test_a_worksheet_type_is_individual(self) -> None:
        assert is_individual_type(_type())

    def test_a_game_type_is_not_individual(self) -> None:
        assert not is_individual_type(_type(game_config=parse_game_config(_MINIMAL).to_dict()))

    def test_a_game_type_is_a_game(self) -> None:
        assert _type(game_config={}).is_game is True
        assert _type().is_game is False
