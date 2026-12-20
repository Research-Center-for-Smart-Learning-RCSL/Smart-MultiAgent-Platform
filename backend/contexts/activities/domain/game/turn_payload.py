"""The submission a committed turn leaves behind ([R30.54]).

A game's turns are recorded as ordinary activity submissions so that the dashboard,
the retention rules and the research export treat a game like any other activity.
The payload is built by the server from a committed move and holds counts only: no
tile value, no tile id and no rack size, because a submission payload reaches the
agent digest and the export, and a rack must reach neither.
"""

from __future__ import annotations

from typing import Any, Final

from contexts.activities.domain.game.errors import GameConfigInvalid
from contexts.activities.domain.game.model import Move, MoveKind
from contexts.activities.domain.models import ValidatorKind

GAME_TURN_VALIDATOR_ID: Final = "game_turn"

_ACTIONS: Final = tuple(kind.value for kind in MoveKind)
_KEYS: Final = ("turn", "action", "automatic", "placed", "sets_added", "sets_removed")

GAME_TURN_PAYLOAD_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "additionalProperties": False,
    "required": list(_KEYS),
    "properties": {
        "turn": {"type": "integer", "minimum": 1},
        "action": {"type": "string", "enum": list(_ACTIONS)},
        "automatic": {"type": "boolean"},
        "placed": {"type": "integer", "minimum": 0},
        "sets_added": {"type": "integer", "minimum": 0},
        "sets_removed": {"type": "integer", "minimum": 0},
    },
}


def build_turn_payload(move: Move) -> dict[str, Any]:
    return {
        "turn": move.turn,
        "action": move.kind.value,
        "automatic": move.automatic,
        "placed": move.placed,
        "sets_added": len(move.added),
        "sets_removed": len(move.removed),
    }


def _is_count(value: object, *, minimum: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= minimum


def turn_payload_errors(payload: dict[str, Any]) -> list[str]:
    """What is wrong with a turn payload; empty when it is the shape this module builds.

    Written out rather than run through a JSON Schema validator because the shape is
    six fixed keys, the check runs once per committed turn, and ``bool`` being an
    ``int`` in Python is exactly the mistake a schema library's defaults would hide.
    """
    errors: list[str] = []
    unexpected = sorted(set(payload) - set(_KEYS))
    if unexpected:
        errors.append(f"unexpected keys: {', '.join(unexpected)}")
    for key in _KEYS:
        if key not in payload:
            errors.append(f"missing {key}")
    if "turn" in payload and not _is_count(payload["turn"], minimum=1):
        errors.append("turn must be an integer of at least 1")
    if "action" in payload and payload["action"] not in _ACTIONS:
        errors.append("action must be play, draw or pass")
    if "automatic" in payload and not isinstance(payload["automatic"], bool):
        errors.append("automatic must be a boolean")
    for key in ("placed", "sets_added", "sets_removed"):
        if key in payload and not _is_count(payload[key], minimum=0):
            errors.append(f"{key} must be a non-negative integer")
    return errors


def turn_detail(payload: dict[str, Any]) -> str:
    """One line for the agent-facing digest of a turn that already passed validation."""
    who = "automatic " if payload["automatic"] else ""
    line = f"turn {payload['turn']}: {who}{payload['action']}"
    if payload["action"] == MoveKind.PLAY.value:
        line += f", {payload['placed']} tiles placed, {payload['sets_added']} sets added"
        if payload["sets_removed"]:
            line += f", {payload['sets_removed']} sets taken apart"
    return line


def assert_game_type_shape(
    game_config: dict[str, Any] | None,
    *,
    payload_schema: dict[str, Any],
    validator_kind: ValidatorKind,
    validator_config: dict[str, Any],
    creativity_scoring: dict[str, Any] | None,
    group_config: dict[str, Any] | None,
) -> None:
    """A game type records its turns through the ``game_turn`` validator and nothing else.

    The turn bridge writes server-built payloads that only that validator understands,
    and a judge would be asked to score a payload of counts. The schema is fixed too, so
    the export's columns for every game type are the same. One rule for every way a type
    is written (the API, an edit, a course file), checked on the effective config, so an
    edit that leaves ``game_config`` alone cannot swap the validator out from under a game.
    """
    if game_config is None:
        return
    if group_config is not None:
        raise GameConfigInvalid("a game type cannot also declare group_config")
    if payload_schema != GAME_TURN_PAYLOAD_SCHEMA:
        raise GameConfigInvalid("a game type must use the fixed game turn payload schema")
    if validator_kind is not ValidatorKind.IN_PROCESS or validator_config.get("validator_id") != (
        GAME_TURN_VALIDATOR_ID
    ):
        raise GameConfigInvalid(f"a game type must use the in-process {GAME_TURN_VALIDATOR_ID} validator")
    if creativity_scoring is not None:
        raise GameConfigInvalid("a game type cannot use creativity scoring")


__all__ = [
    "GAME_TURN_PAYLOAD_SCHEMA",
    "GAME_TURN_VALIDATOR_ID",
    "assert_game_type_shape",
    "build_turn_payload",
    "turn_detail",
    "turn_payload_errors",
]
