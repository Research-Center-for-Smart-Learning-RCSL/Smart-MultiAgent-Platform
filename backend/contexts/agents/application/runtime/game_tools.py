"""The game tools a seated agent gets on its own turn ([R30.58]).

Offered only while the agent holds the seat on turn in its room's running game, so
an agent never sees them otherwise. They take no room, game or seat identifier: the
room is the turn's, the seat is the agent's own, and the version is read when the
call is made. The tile ids in a play are the only model-chosen values, and the game
engine checks each against the table and the agent's own rack, exactly as it does
for a person's play through the HTTP route, because both reach the same
``ActivitiesFacade`` methods.

A **peer** binding ([R34.06]) gets the same two tools in proposal form: they write
nothing and record a :class:`GameProposal` in ``proposal_sink``, which the turn
engine stores on the held reply. The teacher binding's review sees the move with
the reply, and the engine plays it with :func:`play_proposal` only after an approve
or a modify posts the reply.

TRANSACTION AND BROADCAST
-------------------------
A move commits in a session of its own, at once, as a person's move does through
its route. Writing it on the turn's session would hold the game's row locks for the
rest of the agent's turn, up to its last tool round and model call, and the next
player's move would wait on them. So a move stands even if the turn later fails,
and the room is told and the next seated agent woken as soon as it commits.

The move's session must never need a lock the turn's session holds, or the turn
waits on itself until the statement timeout. The turn's session locks the game's
rows only when the same turn starts or ends a round, so the seat is pinned to the
round that was running when the turn began: once that round is ended or replaced,
even uncommitted in this turn, the tools refuse before opening a session.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from contexts.agents.application.runtime.builtin_tools import (
    _marked_unrecorded,
    _reraise_if_infrastructure,
    audit_grant_tool_call,
)
from contexts.agents.application.runtime.tool_registry import Tool, ToolResult
from contexts.agents.domain.models import Agent
from shared_kernel.db.session import async_session

logger = logging.getLogger(__name__)

PLAY_TOOL = "play_game_tiles"
DRAW_TOOL = "draw_game_tile"
#: The names a peer's restricted registry lets through: in a peer's turn they only
#: record a proposal, so they change nothing anyone can see.
GAME_TOOL_NAMES: frozenset[str] = frozenset({PLAY_TOOL, DRAW_TOOL})

#: Where a peer's proposed move rides on its held reply's metadata.
GAME_MOVE_METADATA_KEY = "game_move"

_MAX_SETS = 60
_MAX_SET_TILES = 12

_STRUCTURE_WORDS = {"lr": "left-right", "tb": "top-bottom"}


@dataclass(frozen=True, slots=True)
class GameProposal:
    """A move proposed against one game version: a draw, or the whole next table."""

    base_version: int
    #: ``None`` for a draw.
    table: tuple[tuple[int, ...], ...] | None = None
    #: One per set in a placement game ([R30.55]); empty otherwise.
    structures: tuple[str | None, ...] = ()

    @property
    def is_draw(self) -> bool:
        return self.table is None

    def to_metadata(self) -> dict[str, Any]:
        if self.table is None:
            return {"kind": "draw", "base_version": self.base_version}
        return {
            "kind": "play",
            "base_version": self.base_version,
            "table": [list(tiles) for tiles in self.table],
            "structures": list(self.structures),
        }

    @classmethod
    def from_metadata(cls, raw: object) -> GameProposal | None:
        """The proposal stored on a reply, or ``None`` when absent or malformed."""
        if not isinstance(raw, dict):
            return None
        version = raw.get("base_version")
        if not isinstance(version, int) or isinstance(version, bool):
            return None
        if raw.get("kind") == "draw":
            return cls(base_version=version)
        if raw.get("kind") != "play":
            return None
        table, structures = raw.get("table"), raw.get("structures")
        if (
            not isinstance(table, list)
            or not isinstance(structures, list)
            or len(structures) not in (0, len(table))
        ):
            return None
        if not all(
            isinstance(tiles, list) and all(isinstance(t, int) and not isinstance(t, bool) for t in tiles)
            for tiles in table
        ) or not all(s is None or s in _STRUCTURE_WORDS for s in structures):
            return None
        return cls(
            base_version=version,
            table=tuple(tuple(tiles) for tiles in table),
            structures=tuple(structures),
        )


@dataclass(frozen=True, slots=True)
class PlayedMove:
    activation_id: uuid.UUID
    version: int
    #: The public code of the rule a play broke, which cost a penalty draw.
    rejection: str | None = None


@dataclass(frozen=True, slots=True)
class GameSeat:
    """The seat on turn, held by this agent, resolved for this turn."""

    chatroom_id: uuid.UUID
    agent_id: uuid.UUID
    placement: bool
    #: The round the seat belongs to; a move in any other round is refused.
    activation_id: uuid.UUID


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
        return GameSeat(
            chatroom_id=chatroom_id,
            agent_id=agent_id,
            placement=due.placement,
            activation_id=due.activation_id,
        )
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


async def play_proposal(
    *,
    chatroom_id: uuid.UUID,
    agent_id: uuid.UUID,
    proposal: GameProposal,
    source: str,
    audit_extra: dict[str, str] | None = None,
) -> tuple[PlayedMove, bool]:
    """Make the move on the agent's own seat, commit it, and tell the room.

    Its own session, committed here: see the module docstring. Returns the move and
    whether its audit row was written. A refused request (a stale version, a tile
    not in the rack) raises the activities error and changes nothing; a play that
    breaks a rule is a move, a penalty draw, as for a person.
    """
    from contexts.activities.interfaces.broadcast import dispatch_game_updated
    from contexts.activities.interfaces.facade import ActivitiesFacade

    async with async_session() as db:
        facade = ActivitiesFacade(db)
        if proposal.table is None:
            view = await facade.draw_game(
                chatroom_id=chatroom_id, subject_id=agent_id, base_version=proposal.base_version
            )
            moved = PlayedMove(activation_id=view.activation_id, version=view.version)
            tool_name = DRAW_TOOL
        else:
            result = await facade.play_game(
                chatroom_id=chatroom_id,
                subject_id=agent_id,
                base_version=proposal.base_version,
                table=[list(tiles) for tiles in proposal.table],
                # Sent only in a placement game, as the route does.
                structures=list(proposal.structures) or None,
            )
            moved = PlayedMove(
                activation_id=result.view.activation_id,
                version=result.view.version,
                rejection=result.rejection.public_code if result.rejection is not None else None,
            )
            tool_name = PLAY_TOOL
        recorded = await audit_grant_tool_call(
            db,
            agent_id=agent_id,
            tool_name=tool_name,
            source=source,
            chatroom_id=chatroom_id,
            ok=True,
            extra=audit_extra,
        )
        await db.commit()
    await dispatch_game_updated(chatroom_id, moved.activation_id, moved.version)
    await enqueue_game_turn_check(chatroom_id)
    return moved, recorded


async def enqueue_game_turn_check(chatroom_id: uuid.UUID) -> None:
    """After a commit that may have passed a game turn to a seated agent ([R30.58]).

    A job rather than a call: the wake lives in the app wiring, which a context
    cannot import. Best-effort; a lost enqueue leaves that turn to its clock.
    """
    try:
        from shared_kernel.queue import enqueue

        await enqueue("check_game_turn", str(chatroom_id))
    except Exception:
        logger.warning("game turn check enqueue failed for room %s", chatroom_id, exc_info=True)


def build_game_tools(
    db: AsyncSession,
    *,
    agent: Agent,
    seat: GameSeat,
    propose_only: bool,
    proposal_sink: list[GameProposal],
) -> list[Tool]:
    """``play_game_tiles`` and ``draw_game_tile`` for one turn of a seated agent.

    ``db`` is the turn's session, used only to read whose turn it is; a move commits
    in a session of its own.
    """
    moved: list[PlayedMove] = []

    async def _current_version() -> int | None:
        from contexts.activities.interfaces.facade import ActivitiesFacade

        due = await ActivitiesFacade(db).game_turn_due(seat.chatroom_id)
        if due is None or due.agent_id != agent.id or due.activation_id != seat.activation_id:
            return None
        return due.version

    async def _move(proposal: GameProposal | None) -> ToolResult:
        if moved or proposal_sink:
            return ToolResult(content="You have already made your move this turn.", is_error=True)
        version = await _current_version()
        if version is None:
            return ToolResult(content="It is not your turn, so nothing was played.", is_error=True)
        proposal = GameProposal(
            base_version=version,
            table=proposal.table if proposal else None,
            structures=proposal.structures if proposal else (),
        )
        if propose_only:
            proposal_sink.append(proposal)
            return ToolResult(
                content=(
                    "Proposed. The teacher agent checks your move with your reply; it is made only if "
                    "they approve it. Write your one short sentence about the move now."
                )
            )
        try:
            move, recorded = await play_proposal(
                chatroom_id=seat.chatroom_id, agent_id=agent.id, proposal=proposal, source="game_seat"
            )
        except Exception as exc:
            _reraise_if_infrastructure(exc, "game")
            return ToolResult(content=_refusal(exc), is_error=True)
        moved.append(move)
        if proposal.is_draw:
            content = "Drew one tile. Your turn is over."
        elif move.rejection is not None:
            content = (
                f"The play broke a rule ({move.rejection}), so it was not placed and you drew a "
                "penalty tile. Your turn is over."
            )
        else:
            content = "Played. Your turn is over."
        return ToolResult(content=content) if recorded else _marked_unrecorded(content)

    async def _play(args: dict[str, Any]) -> ToolResult:
        parsed = _parse_table(args.get("table"), placement=seat.placement)
        if isinstance(parsed, str):
            return ToolResult(content=parsed, is_error=True)
        table, structures = parsed
        return await _move(
            GameProposal(
                base_version=0,
                table=tuple(tuple(tiles) for tiles in table),
                structures=tuple(structures) if seat.placement else (),
            )
        )

    async def _draw(_args: dict[str, Any]) -> ToolResult:
        return await _move(None)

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


def describe_proposal(proposal: GameProposal, faces: dict[int, str]) -> str:
    """A proposed move in words, for the teacher agent's review ([R34.06]).

    Built only from tile ids, the two structure words and lexicon faces, each face
    clipped to one short line, so nothing a model or a person wrote reaches the
    teacher's prompt outside the framed draft.
    """
    if proposal.table is None:
        return "draw one tile from the pile"
    parts = []
    structures = proposal.structures or (None,) * len(proposal.table)
    for tiles, structure in zip(proposal.table, structures, strict=False):
        text = "+".join(_face(faces.get(t)) or f"#{t}" for t in tiles)
        if structure in _STRUCTURE_WORDS:
            text += f" ({_STRUCTURE_WORDS[structure]})"
        parts.append(text)
    return "leave the table as: " + "; ".join(parts)


_FACE_MAX = 8


def _face(face: str | None) -> str:
    return " ".join((face or "").split())[:_FACE_MAX]


__all__ = [
    "DRAW_TOOL",
    "GAME_MOVE_METADATA_KEY",
    "GAME_TOOL_NAMES",
    "PLAY_TOOL",
    "GameProposal",
    "GameSeat",
    "PlayedMove",
    "build_game_tools",
    "describe_proposal",
    "enqueue_game_turn_check",
    "play_proposal",
    "resolve_game_seat",
]
