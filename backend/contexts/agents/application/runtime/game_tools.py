"""The game tools a seated agent gets on its own turn ([R30.58]).

Offered only while the agent holds the seat on turn in its room's running game, so
an agent never sees them otherwise. They take no room, game or seat identifier: the
room is the turn's, the seat is the agent's own, and the version is read when the
call is made. The tile ids in a play are the only model-chosen values, and the game
engine checks each against the table and the agent's own rack, exactly as it does
for a person's play through the HTTP route, because both reach the same
``ActivitiesFacade`` methods.

A **peer** binding ([R34.06]) gets the same two tools in proposal form: they write
nothing and record the move in ``proposal_sink``, which the turn engine stores on
the held reply. The teacher binding's review sees the move with the reply, and the
engine plays it only after an approve or a modify posts the reply.

TRANSACTION AND BROADCAST
-------------------------
A direct move writes on the turn's own session and does not commit, like the
activity tools. Each success appends a descriptor to ``move_sink``, which the engine
drains after its commit to tell the room and to wake the next seated agent. A turn
that fails rolls back, and the move with it.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from contexts.agents.application.runtime.tool_registry import Tool, ToolResult
from contexts.agents.domain.models import Agent

logger = logging.getLogger(__name__)

PLAY_TOOL = "play_game_tiles"
DRAW_TOOL = "draw_game_tile"
#: The names a peer's restricted registry lets through: in a peer's turn they only
#: record a proposal, so they change nothing anyone can see.
GAME_TOOL_NAMES: frozenset[str] = frozenset({PLAY_TOOL, DRAW_TOOL})

EVENT_GAME_MOVED = "game_moved"

_MAX_SETS = 60
_MAX_SET_TILES = 12

_STRUCTURE_WORDS = {"lr": "left-right", "tb": "top-bottom"}


@dataclass(frozen=True, slots=True)
class GameSeat:
    """The seat on turn, held by this agent, resolved for this turn."""

    chatroom_id: uuid.UUID
    agent_id: uuid.UUID
    placement: bool


async def resolve_game_seat(
    db: AsyncSession, *, chatroom_id: uuid.UUID | None, agent_id: uuid.UUID
) -> GameSeat | None:
    """The agent's seat when it holds the turn in the room's game, else ``None``.

    Fails closed: any error reading the game yields no tools.
    """
    if chatroom_id is None:
        return None
    try:
        from contexts.activities.interfaces.facade import ActivitiesFacade

        due = await ActivitiesFacade(db).game_turn_due(chatroom_id)
        if due is None or due.agent_id != agent_id:
            return None
        return GameSeat(chatroom_id=chatroom_id, agent_id=agent_id, placement=due.placement)
    except Exception:
        logger.warning(
            "game seat resolution failed for agent %s in room %s; offering no game tools",
            agent_id,
            chatroom_id,
            exc_info=True,
        )
        return None


def _parse_table(raw: Any, *, placement: bool) -> tuple[list[list[int]], list[str | None]] | str:
    """The proposed table, or a message saying what is wrong with it."""
    if not isinstance(raw, list) or not raw:
        return "table must list every set that will be on the table after your move."
    if len(raw) > _MAX_SETS:
        return f"table may hold at most {_MAX_SETS} sets."
    sets: list[list[int]] = []
    structures: list[str | None] = []
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            return f"set {index} must be an object with tiles."
        tiles = item.get("tiles")
        if (
            not isinstance(tiles, list)
            or not tiles
            or len(tiles) > _MAX_SET_TILES
            or not all(isinstance(t, int) and not isinstance(t, bool) for t in tiles)
        ):
            return f"set {index} must list its tile ids as integers."
        structure = item.get("structure")
        if structure is not None and structure not in _STRUCTURE_WORDS:
            return f"set {index} has an unknown structure; use lr or tb."
        if placement and len(tiles) == 2 and structure is None:
            return f"set {index} has two tiles and needs a structure, lr or tb."
        sets.append([int(t) for t in tiles])
        structures.append(structure if placement and len(tiles) == 2 else None)
    return sets, structures


def _refusal(exc: Exception) -> str:
    """What a refused request tells the model; it cost nothing."""
    from contexts.activities.domain.game.errors import (
        GameFinished,
        GameNotYourTurn,
        GameRuleError,
        GameVersionConflict,
        NoTilePlayed,
        TableTileRemoved,
        TileNotInRack,
        UnknownTile,
    )

    if isinstance(exc, GameVersionConflict | GameNotYourTurn | GameFinished):
        return "It is no longer your turn, so nothing was played."
    if isinstance(exc, TableTileRemoved):
        return "Every tile already on the table must stay on the table. Nothing was played; try again."
    if isinstance(exc, NoTilePlayed):
        return "A play must add at least one tile from your rack. Nothing was played; try again or draw."
    if isinstance(exc, TileNotInRack | UnknownTile):
        return "A tile id is neither on the table nor in your rack. Nothing was played; try again."
    if isinstance(exc, GameRuleError):
        return f"The play was not accepted ({exc.public_code}). Nothing was played; try again or draw."
    return "The move could not be made. Nothing was played."


def build_game_tools(
    db: AsyncSession,
    *,
    agent: Agent,
    seat: GameSeat,
    propose_only: bool,
    move_sink: list[dict[str, Any]],
    proposal_sink: dict[str, Any],
) -> list[Tool]:
    """``play_game_tiles`` and ``draw_game_tile`` for one turn of a seated agent."""

    async def _current_version() -> int | None:
        from contexts.activities.interfaces.facade import ActivitiesFacade

        due = await ActivitiesFacade(db).game_turn_due(seat.chatroom_id)
        if due is None or due.agent_id != agent.id:
            return None
        return due.version

    def _already_moved() -> ToolResult | None:
        if move_sink or proposal_sink:
            return ToolResult(content="You have already made your move this turn.", is_error=True)
        return None

    async def _play(args: dict[str, Any]) -> ToolResult:
        if (done := _already_moved()) is not None:
            return done
        parsed = _parse_table(args.get("table"), placement=seat.placement)
        if isinstance(parsed, str):
            return ToolResult(content=parsed, is_error=True)
        table, structures = parsed
        version = await _current_version()
        if version is None:
            return ToolResult(content="It is not your turn, so nothing was played.", is_error=True)
        if propose_only:
            proposal_sink.update(
                {"kind": "play", "base_version": version, "table": table, "structures": structures}
            )
            return ToolResult(
                content=(
                    "Proposed. The teacher agent checks your move with your reply; it is played only "
                    "if they approve it. Write your one short sentence about the move now."
                )
            )
        from contexts.activities.interfaces.facade import ActivitiesFacade

        try:
            result = await ActivitiesFacade(db).play_game(
                chatroom_id=seat.chatroom_id,
                subject_id=agent.id,
                base_version=version,
                table=table,
                structures=structures if seat.placement else None,
            )
        except Exception as exc:
            _reraise_if_infrastructure(exc)
            return ToolResult(content=_refusal(exc), is_error=True)
        move_sink.append(
            {
                "kind": EVENT_GAME_MOVED,
                "chatroom_id": seat.chatroom_id,
                "activation_id": result.view.activation_id,
                "version": result.view.version,
            }
        )
        await _audit(db, agent=agent, tool_name=PLAY_TOOL, chatroom_id=seat.chatroom_id)
        if result.rejection is not None:
            return ToolResult(
                content=(
                    f"The play broke a rule ({result.rejection.public_code}), so it was not placed and "
                    "you drew a penalty tile. Your turn is over."
                )
            )
        return ToolResult(content="Played. Your turn is over.")

    async def _draw(_args: dict[str, Any]) -> ToolResult:
        if (done := _already_moved()) is not None:
            return done
        version = await _current_version()
        if version is None:
            return ToolResult(content="It is not your turn, so nothing was drawn.", is_error=True)
        if propose_only:
            proposal_sink.update({"kind": "draw", "base_version": version})
            return ToolResult(
                content=(
                    "Proposed. The teacher agent checks your move with your reply; you draw only if "
                    "they approve it. Write your one short sentence about the move now."
                )
            )
        from contexts.activities.interfaces.facade import ActivitiesFacade

        try:
            view = await ActivitiesFacade(db).draw_game(
                chatroom_id=seat.chatroom_id, subject_id=agent.id, base_version=version
            )
        except Exception as exc:
            _reraise_if_infrastructure(exc)
            return ToolResult(content=_refusal(exc), is_error=True)
        move_sink.append(
            {
                "kind": EVENT_GAME_MOVED,
                "chatroom_id": seat.chatroom_id,
                "activation_id": view.activation_id,
                "version": view.version,
            }
        )
        await _audit(db, agent=agent, tool_name=DRAW_TOOL, chatroom_id=seat.chatroom_id)
        return ToolResult(content="Drew one tile. Your turn is over.")

    structure_note = (
        " Every two-tile set needs structure lr (side by side) or tb (stacked), with its "
        "components in reading order."
        if seat.placement
        else ""
    )
    play_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "table": {
                "type": "array",
                "maxItems": _MAX_SETS,
                "description": (
                    "Every set that will be on the table after your move, including the sets "
                    "already there that you leave unchanged, in any order. Each set lists tile ids "
                    "in order (the number after # in the activity state)." + structure_note
                ),
                "items": {
                    "type": "object",
                    "properties": {
                        "tiles": {
                            "type": "array",
                            "items": {"type": "integer"},
                            "minItems": 1,
                            "maxItems": _MAX_SET_TILES,
                        },
                        "structure": {"type": "string", "enum": list(_STRUCTURE_WORDS)},
                    },
                    "required": ["tiles"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["table"],
        "additionalProperties": False,
    }
    verb = "Propose" if propose_only else "Make"
    return [
        Tool(
            name=PLAY_TOOL,
            description=(
                f"{verb} your play in the tile game on your own turn: place sets from your rack on "
                "the shared table, optionally taking table sets apart within the limits. A play that "
                "breaks a rule costs your turn with a penalty draw. Call it at most once, or call "
                f"{DRAW_TOOL} instead."
            ),
            input_schema=play_schema,
            invoke=_play,
        ),
        Tool(
            name=DRAW_TOOL,
            description=(
                f"{verb} your move as drawing one tile from the pile, which ends your turn. Use it when "
                "you cannot or choose not to play. Takes no arguments."
            ),
            input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            invoke=_draw,
        ),
    ]


def describe_proposal(proposal: dict[str, Any], faces: dict[int, str]) -> str:
    """A proposed move in words, for the teacher agent's review ([R34.06])."""
    if proposal.get("kind") == "draw":
        return "draw one tile from the pile"
    parts = []
    for tiles, structure in zip(
        proposal.get("table", []),
        proposal.get("structures", []) or [None] * len(proposal.get("table", [])),
        strict=False,
    ):
        text = "+".join(faces.get(int(t), f"#{t}") for t in tiles)
        if structure in _STRUCTURE_WORDS:
            text += f" ({_STRUCTURE_WORDS[structure]})"
        parts.append(text)
    return "leave the table as: " + "; ".join(parts)


def _reraise_if_infrastructure(exc: Exception) -> None:
    from contexts.agents.application.runtime.builtin_tools import _reraise_if_infrastructure as impl

    impl(exc, "game")


async def _audit(db: AsyncSession, *, agent: Agent, tool_name: str, chatroom_id: uuid.UUID) -> None:
    """The ``mcp.tool_invoked`` trail, isolated like every tool audit."""
    try:
        from shared_kernel import audit

        await audit.emit(
            db,
            audit.AuditEvent(
                action="mcp.tool_invoked",
                resource_type="agent",
                resource_id=agent.id,
                metadata={
                    "tool": tool_name,
                    "source": "game_seat",
                    "chatroom_id": str(chatroom_id),
                    "ok": True,
                },
            ),
            isolated=True,
        )
    except Exception:
        logger.error("Failed to write game tool audit event", exc_info=True)


__all__ = [
    "DRAW_TOOL",
    "EVENT_GAME_MOVED",
    "GAME_TOOL_NAMES",
    "PLAY_TOOL",
    "GameSeat",
    "build_game_tools",
    "describe_proposal",
    "resolve_game_seat",
]
