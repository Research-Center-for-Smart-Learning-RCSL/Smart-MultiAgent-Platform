"""The ``game_config`` of a game activity type ([R30.50]).

Plain Python rather than a Pydantic model because the platform-install path and the
type service must run the same rule, and the domain stays framework-free. Unknown
keys are refused: a misspelt constraint that silently fell back to its default would
change the difficulty of a study without anyone noticing.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from contexts.activities.domain.game.errors import GameConfigInvalid
from contexts.activities.domain.game.model import Rules, TileUnit

LEXICON_KEY = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

TURN_SECONDS_RANGE = (10, 900)
RACK_SIZE_RANGE = (3, 12)
PILE_SIZE_RANGE = (0, 60)
MAX_DISMANTLES_CEILING = 99

DEFAULT_RACK_SIZE = 8
DEFAULT_PILE_SIZE = 6

# What a participant may be shown of a type's rules. The deal sizes and the lexicon
# key stay out: they are operator tuning, and the sizes are visible in play anyway.
PUBLIC_RULE_KEYS = ("unit", "min_set_size", "max_dismantles", "max_dismantles_per_turn", "turn_seconds")

_REQUIRED = ("unit", "min_set_size", "turn_seconds", "lexicon")
_OPTIONAL = (
    "max_dismantles",
    "max_dismantles_per_turn",
    "rack_size",
    "pile_size",
    "deal_set",
    "deal",
    "placement",
    "agent_seats",
)


@dataclass(frozen=True, slots=True)
class GameConfig:
    unit: TileUnit
    min_set_size: int
    max_dismantles: int | None
    turn_seconds: int
    rack_size: int
    pile_size: int
    lexicon: str
    max_dismantles_per_turn: int | None = None
    # The fixed deal every activation of the type plays ([R30.57]). Both or neither.
    deal_set: str | None = None
    deal: str | None = None
    placement: bool = False
    # Rounds of the type may seat agents the room creator chose ([R30.58]).
    agent_seats: bool = False

    def rules(self) -> Rules:
        return Rules(
            unit=self.unit,
            min_set_size=self.min_set_size,
            max_dismantles=self.max_dismantles,
            turn_seconds=self.turn_seconds,
            max_dismantles_per_turn=self.max_dismantles_per_turn,
            placement=self.placement,
        )

    def to_dict(self) -> dict[str, Any]:
        """The canonical stored form, so resubmitting a config is never a change.

        The keys added in phase 2 are left out while unset, so a config stored
        before them is still in canonical form and an edit that does not touch
        them is still no change.
        """
        stored: dict[str, Any] = {
            "unit": self.unit.value,
            "min_set_size": self.min_set_size,
            "max_dismantles": self.max_dismantles,
            "turn_seconds": self.turn_seconds,
            "rack_size": self.rack_size,
            "pile_size": self.pile_size,
            "lexicon": self.lexicon,
        }
        later = {
            "max_dismantles_per_turn": self.max_dismantles_per_turn,
            "deal_set": self.deal_set,
            "deal": self.deal,
        }
        stored.update({key: value for key, value in later.items() if value is not None})
        # Stored only when on, for the same reason: a type stored before phase 3 is off.
        if self.placement:
            stored["placement"] = True
        if self.agent_seats:
            stored["agent_seats"] = True
        return stored


def public_rules(game_config: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The participant-visible rules of a stored ``game_config``; ``None`` for a worksheet.

    Projects without re-validating: the config was checked when the type was
    registered, and a realtime payload must not be lost to a parse error.
    """
    if not game_config:
        return None
    rules = {key: game_config.get(key) for key in PUBLIC_RULE_KEYS}
    rules["placement"] = game_config.get("placement") is True
    return rules


def parse_game_config(raw: Any) -> GameConfig:
    if not isinstance(raw, Mapping):
        raise GameConfigInvalid("game_config must be an object")
    unknown = sorted(set(raw) - set(_REQUIRED) - set(_OPTIONAL))
    if unknown:
        raise GameConfigInvalid(f"game_config has unknown keys: {', '.join(map(str, unknown))}")
    missing = [key for key in _REQUIRED if key not in raw]
    if missing:
        raise GameConfigInvalid(f"game_config is missing: {', '.join(missing)}")

    unit_raw = raw["unit"]
    try:
        unit = TileUnit(unit_raw)
    except ValueError as exc:
        raise GameConfigInvalid("game_config.unit must be 'component' or 'character'") from exc
    lexicon = raw["lexicon"]
    if not isinstance(lexicon, str) or not LEXICON_KEY.fullmatch(lexicon):
        raise GameConfigInvalid("game_config.lexicon must be 1 to 64 letters, digits, hyphens or underscores")
    max_dismantles = raw.get("max_dismantles")
    if max_dismantles is not None:
        max_dismantles = _bounded(raw, "max_dismantles", 1, MAX_DISMANTLES_CEILING)
    per_turn = raw.get("max_dismantles_per_turn")
    if per_turn is not None:
        per_turn = _bounded(raw, "max_dismantles_per_turn", 1, MAX_DISMANTLES_CEILING)
    deal_set, deal = raw.get("deal_set"), raw.get("deal")
    if (deal_set is None) != (deal is None):
        raise GameConfigInvalid("game_config.deal_set and game_config.deal are set together or not at all")
    if deal is not None and max_dismantles is not None:
        # A deal is verified per turn only; such a type could register and then never start.
        raise GameConfigInvalid(
            "game_config.max_dismantles cannot be set with a deal; use max_dismantles_per_turn"
        )
    for key, value in (("deal_set", deal_set), ("deal", deal)):
        if value is not None and (not isinstance(value, str) or not LEXICON_KEY.fullmatch(value)):
            raise GameConfigInvalid(
                f"game_config.{key} must be 1 to 64 letters, digits, hyphens or underscores"
            )
    placement = raw.get("placement", False)
    if not isinstance(placement, bool):
        raise GameConfigInvalid("game_config.placement must be true or false")
    if placement and unit is not TileUnit.COMPONENT:
        raise GameConfigInvalid("game_config.placement is judged only for the component unit")
    agent_seats = raw.get("agent_seats", False)
    if not isinstance(agent_seats, bool):
        raise GameConfigInvalid("game_config.agent_seats must be true or false")
    return GameConfig(
        unit=unit,
        min_set_size=_bounded(raw, "min_set_size", 2, 4),
        max_dismantles=max_dismantles,
        turn_seconds=_bounded(raw, "turn_seconds", *TURN_SECONDS_RANGE),
        rack_size=_bounded(raw, "rack_size", *RACK_SIZE_RANGE, default=DEFAULT_RACK_SIZE),
        pile_size=_bounded(raw, "pile_size", *PILE_SIZE_RANGE, default=DEFAULT_PILE_SIZE),
        lexicon=lexicon,
        max_dismantles_per_turn=per_turn,
        deal_set=deal_set,
        deal=deal,
        placement=placement,
        agent_seats=agent_seats,
    )


def _bounded(raw: Mapping[str, Any], key: str, low: int, high: int, *, default: int | None = None) -> int:
    value = raw.get(key, default)
    # bool is an int in Python, and {"rack_size": true} would otherwise read as 1.
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise GameConfigInvalid(f"game_config.{key} must be an integer from {low} to {high}")
    return int(value)
