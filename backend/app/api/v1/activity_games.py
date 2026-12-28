"""Chinese Rummy routes under a room ([R30.50] to [R30.55]).

Four endpoints: read the game as the caller may see it, play a table, draw, and
show the room what the caller is arranging on their turn. Every one answers from the
caller's own seat, so there is no way to name another participant's rack, and the
broadcast after a write carries a version and nothing else (see
``dispatch_game_updated``).

Access follows the room: a caller who cannot read the room, or cannot find it, is
told the game does not exist, so the route does not confirm that a room or a game is
there. A caller who can read the room but holds no seat sees the public view and is
refused a move.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.wiring.platform_wakes import dispatch_game_turn
from contexts.activities.domain.game.errors import GameNotFound
from contexts.activities.interfaces.broadcast import dispatch_game_staged, dispatch_game_updated
from contexts.activities.interfaces.facade import (
    ActivitiesFacade,
    GameView,
    MoveView,
    SetView,
    StagingView,
    Structure,
    SummaryView,
    TileView,
)
from contexts.conversation.interfaces.access import (
    ChatroomNotFound,
    ForbiddenInRoom,
    ensure_can_read,
    ensure_can_send,
    resolve_room_access,
)
from shared_kernel.auth.dependencies import current_principal
from shared_kernel.auth.permissions import Principal
from shared_kernel.auth.ratelimit import check_raw
from shared_kernel.db.session import db_session

router = APIRouter(prefix="/api/chatrooms", tags=["activity-games"])

# Every answer carries the caller's own rack, so no cache between the server and the
# caller's screen may keep one to serve to someone else.
_NO_STORE = "private, no-store"

# Bounds on a proposed table, sized to the largest game the configuration allows
# (10 seats of 12 tiles and a pile of 60 is 180 tiles) with room to spare, so an
# honest client never meets them and a hostile body is refused before any rule runs.
_MAX_TILE_ID = 999
_MAX_SETS = 100
_MAX_SET_TILES = 12
_MAX_VERSION = 2**31 - 1

# A turn lasts at least ten seconds, so this is generous to a player trying
# arrangements and still bounds a script.
_WRITES_PER_WINDOW = 30
_WRITE_WINDOW_SECONDS = 60
# Staging is debounced on the client, about one upload a second while tiles move.
_STAGING_PER_WINDOW = 120

# Strict, so the contract is exactly an integer: "3", 3.0 and true are refused
# rather than coerced into a tile id or a version.
_TileId = Annotated[int, Field(strict=True, ge=0, le=_MAX_TILE_ID)]
_TileSet = Annotated[list[_TileId], Field(min_length=1, max_length=_MAX_SET_TILES)]
_Version = Annotated[int, Field(strict=True, ge=0, le=_MAX_VERSION)]
# How a component set is arranged, in a game that judges placement ([R30.55]).
_Structure = Literal["lr", "tb"]


class PlayIn(BaseModel):
    """The whole next table, as sets of tile ids, and the version it was built on."""

    model_config = ConfigDict(extra="forbid")

    base_version: _Version
    table: list[_TileSet] = Field(max_length=_MAX_SETS)
    #: Parallel to ``table``: each set's structure in a game that judges placement,
    #: null for a set that takes none. Empty, or left out, in a game that does not.
    structures: list[_Structure | None] = Field(default_factory=list, max_length=_MAX_SETS)


class DrawIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_version: _Version


class StagingIn(BaseModel):
    """What the caller is arranging: sets in progress and table tiles not yet placed."""

    model_config = ConfigDict(extra="forbid")

    base_version: _Version
    sets: list[_TileSet] = Field(max_length=_MAX_SETS)
    loose: list[_TileId] = Field(max_length=_MAX_TILE_ID + 1)
    #: Parallel to ``sets``, as in a play.
    structures: list[_Structure | None] = Field(default_factory=list, max_length=_MAX_SETS)


class TileOut(BaseModel):
    id: int
    value: str


class SeatOut(BaseModel):
    seat: int
    subject_id: uuid.UUID
    is_guest: bool
    rack_count: int
    #: Hands are open to the room ([R30.52]): every seat's tiles, for every reader.
    tiles: list[TileOut]
    #: A seated agent ([R30.58]), which the board marks.
    is_agent: bool = False


class GameRulesOut(BaseModel):
    """The rules in force, which participants are shown ([R30.50])."""

    unit: Literal["component", "character"]
    min_set_size: int
    max_dismantles: int | None
    #: Sets one turn may take apart; null when only the round-wide limit applies.
    max_dismantles_per_turn: int | None = None
    turn_seconds: int
    #: Component sets must match their character's order and structure ([R30.55]).
    placement: bool = False


class SetOut(BaseModel):
    tiles: list[TileOut]
    #: What the set forms in the lexicon.
    forms: list[str]
    #: How the set is arranged, in a game that judges placement.
    structure: _Structure | None = None


class MoveOut(BaseModel):
    """One committed turn. A draw names no tile."""

    n: int
    seat: int
    turn: int
    kind: Literal["play", "draw", "pass"]
    automatic: bool
    penalty: bool
    placed: int
    added: list[SetOut]
    removed: list[SetOut]


class GameSummaryOut(BaseModel):
    turns: int
    plays: int
    draws: int
    passes: int
    automatic: int
    penalties: int
    refused: int
    dismantles_used: int
    tiles_left: int


class StagingOut(BaseModel):
    """The arrangement of the player on turn, read only; never judged."""

    seat: int
    sets: list[list[TileOut]]
    loose: list[TileOut]
    #: Parallel to ``sets`` in a game that judges placement, else empty.
    structures: list[_Structure | None] = Field(default_factory=list)


class GameStateOut(BaseModel):
    """The game as one caller may see it.

    ``my_rack`` is the caller's own tiles and is null for a caller with no seat.
    Every seat's tiles are in ``seats`` as well, since hands are open to the room;
    the pile is a count.
    """

    game_id: uuid.UUID
    activation_id: uuid.UUID
    version: int
    status: Literal["active", "finished"]
    end_reason: Literal["all_racks_empty", "stalled", "time_up", "ended"] | None
    rules: GameRulesOut
    turn: int
    seat: int
    turn_deadline: dt.datetime
    pile_count: int
    dismantles_used: int
    table: list[list[TileOut]]
    seats: list[SeatOut]
    my_seat: int | None
    my_rack: list[TileOut] | None
    #: Per table set, in table order, what it forms.
    table_forms: list[list[str]]
    #: Per table set, its structure in a game that judges placement; empty otherwise.
    table_structures: list[_Structure | None] = Field(default_factory=list)
    recent_moves: list[MoveOut]
    summary: GameSummaryOut | None
    staging: StagingOut | None


class GameRejectionOut(BaseModel):
    """The rule a refused play broke. The turn has ended with a penalty draw."""

    code: str
    set_index: int | None


class GamePlayOutcomeOut(BaseModel):
    accepted: bool
    rejection: GameRejectionOut | None
    state: GameStateOut


def _tiles(tiles: tuple[TileView, ...]) -> list[TileOut]:
    return [TileOut(id=t.id, value=t.value) for t in tiles]


_MoveKind = Literal["play", "draw", "pass"]
# The stored kind is constrained by ck_activity_game_moves_kind; this narrows it for
# the response model, and a kind outside it would fail loudly here.
_MOVE_KINDS: dict[str, _MoveKind] = {"play": "play", "draw": "draw", "pass": "pass"}
_STRUCTURES: dict[str, _Structure] = {"lr": "lr", "tb": "tb"}


def _structure_out(structure: Structure | None) -> _Structure | None:
    return _STRUCTURES[structure.value] if structure is not None else None


def _set_out(s: SetView) -> SetOut:
    return SetOut(tiles=_tiles(s.tiles), forms=list(s.forms), structure=_structure_out(s.structure))


def _move_out(m: MoveView) -> MoveOut:
    return MoveOut(
        n=m.n,
        seat=m.seat,
        turn=m.turn,
        kind=_MOVE_KINDS[m.kind],
        automatic=m.automatic,
        penalty=m.penalty,
        placed=m.placed,
        added=[_set_out(s) for s in m.added],
        removed=[_set_out(s) for s in m.removed],
    )


def _summary_out(s: SummaryView) -> GameSummaryOut:
    return GameSummaryOut(
        turns=s.turns,
        plays=s.plays,
        draws=s.draws,
        passes=s.passes,
        automatic=s.automatic,
        penalties=s.penalties,
        refused=s.refused,
        dismantles_used=s.dismantles_used,
        tiles_left=s.tiles_left,
    )


def _staging_out(s: StagingView) -> StagingOut:
    return StagingOut(
        seat=s.seat,
        sets=[_tiles(tiles) for tiles in s.sets],
        loose=_tiles(s.loose),
        structures=[_structure_out(st) for st in s.structures],
    )


def _state_out(view: GameView) -> GameStateOut:
    rules: dict[str, Any] = view.rules
    return GameStateOut(
        game_id=view.game_id,
        activation_id=view.activation_id,
        version=view.version,
        status=view.status.value,
        end_reason=view.end_reason.value if view.end_reason is not None else None,
        rules=GameRulesOut(**rules),
        turn=view.turn,
        seat=view.seat,
        turn_deadline=view.turn_deadline,
        pile_count=view.pile_count,
        dismantles_used=view.dismantles_used,
        table=[_tiles(tiles) for tiles in view.table],
        seats=[
            SeatOut(
                seat=s.seat,
                subject_id=s.subject_id,
                is_guest=s.is_guest,
                rack_count=s.rack_count,
                tiles=_tiles(s.tiles) if s.tiles is not None else [],
                is_agent=s.is_agent,
            )
            for s in view.seats
        ],
        my_seat=view.my_seat,
        my_rack=_tiles(view.my_rack) if view.my_rack is not None else None,
        table_forms=[list(forms) for forms in view.table_forms],
        table_structures=[_structure_out(st) for st in view.table_structures],
        recent_moves=[_move_out(m) for m in view.recent_moves],
        summary=_summary_out(view.summary) if view.summary is not None else None,
        staging=_staging_out(view.staging) if view.staging is not None else None,
    )


async def _authorize(db: AsyncSession, principal: Principal, chatroom_id: uuid.UUID, *, send: bool) -> None:
    """Room access for a game route.

    A caller who may not read the room, or for whom it does not resolve, gets the
    same not-found as a room with no game. A caller who may read it but not send
    keeps the room's own refusal for a write, since they can see the game anyway.
    """
    try:
        access = await resolve_room_access(db, principal=principal, chatroom_id=chatroom_id)
        ensure_can_read(access, is_admin=principal.is_admin)
    except (ChatroomNotFound, ForbiddenInRoom) as exc:
        raise GameNotFound(str(chatroom_id)) from exc
    if send:
        ensure_can_send(access, is_admin=principal.is_admin)


async def _enforce_write_rate_limit(
    principal: Principal, *, bucket: str = "activity-game", max_count: int = _WRITES_PER_WINDOW
) -> None:
    decision = await check_raw(
        key=f"rl:{bucket}:{principal.user_id}",
        window_sec=_WRITE_WINDOW_SECONDS,
        max_count=max_count,
    )
    if not decision.allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many game moves; slow down",
            headers={"Retry-After": str(decision.retry_after_seconds)},
        )


@router.get("/{chatroom_id}/activity-game")
async def get_activity_game(
    response: Response,
    chatroom_id: uuid.UUID = Path(...),
    principal: Principal = Depends(current_principal),
    db: AsyncSession = Depends(db_session),
) -> GameStateOut:
    """The room's game, with the caller's own rack and nobody else's.

    Reading can persist turns that expired, so this commits, and tells the room when
    it did: every other client still holds the old version.
    """
    response.headers["Cache-Control"] = _NO_STORE
    await _authorize(db, principal, chatroom_id, send=False)
    result = await ActivitiesFacade(db).read_game(
        chatroom_id=chatroom_id, viewer_subject_id=principal.user_id
    )
    await db.commit()
    if result.changed:
        await dispatch_game_updated(chatroom_id, result.view.activation_id, result.view.version)
        await dispatch_game_turn(db, chatroom_id)
    return _state_out(result.view)


@router.post("/{chatroom_id}/activity-game/plays")
async def play_activity_game(
    body: PlayIn,
    response: Response,
    chatroom_id: uuid.UUID = Path(...),
    principal: Principal = Depends(current_principal),
    db: AsyncSession = Depends(db_session),
) -> GamePlayOutcomeOut:
    """Propose the next table, accepted or refused whole.

    A proposal that breaks a rule of the game (a set that forms nothing, of the wrong
    size, or too many sets taken apart) is recorded and ends the turn with a penalty
    draw, so it is answered 200 with the rule broken and the new state. A malformed
    or stale request costs nothing and keeps its error status.
    """
    response.headers["Cache-Control"] = _NO_STORE
    await _authorize(db, principal, chatroom_id, send=True)
    await _enforce_write_rate_limit(principal)
    result = await ActivitiesFacade(db).play_game(
        chatroom_id=chatroom_id,
        subject_id=principal.user_id,
        base_version=body.base_version,
        table=body.table,
        # Empty means none were sent, which is what every play of a game without placement does.
        structures=body.structures or None,
    )
    await db.commit()
    view = result.view
    await dispatch_game_updated(chatroom_id, view.activation_id, view.version)
    await dispatch_game_turn(db, chatroom_id)
    rejection = result.rejection
    return GamePlayOutcomeOut(
        accepted=rejection is None,
        rejection=(
            GameRejectionOut(code=rejection.public_code, set_index=rejection.set_index)
            if rejection is not None
            else None
        ),
        state=_state_out(view),
    )


@router.put("/{chatroom_id}/activity-game/staging", status_code=status.HTTP_204_NO_CONTENT)
async def put_activity_game_staging(
    body: StagingIn,
    chatroom_id: uuid.UUID = Path(...),
    principal: Principal = Depends(current_principal),
    db: AsyncSession = Depends(db_session),
) -> Response:
    """Show the room the arrangement the caller is building on their turn ([R30.56])."""
    await _authorize(db, principal, chatroom_id, send=True)
    await _enforce_write_rate_limit(principal, bucket="activity-game-staging", max_count=_STAGING_PER_WINDOW)
    published = await ActivitiesFacade(db).put_game_staging(
        chatroom_id=chatroom_id,
        subject_id=principal.user_id,
        base_version=body.base_version,
        sets=body.sets,
        loose=body.loose,
        structures=body.structures or None,
    )
    if published is not None:
        await dispatch_game_staged(chatroom_id, published.activation_id, published.version)
    return Response(status_code=status.HTTP_204_NO_CONTENT, headers={"Cache-Control": _NO_STORE})


@router.post("/{chatroom_id}/activity-game/draws")
async def draw_activity_game(
    body: DrawIn,
    response: Response,
    chatroom_id: uuid.UUID = Path(...),
    principal: Principal = Depends(current_principal),
    db: AsyncSession = Depends(db_session),
) -> GameStateOut:
    """Take the top tile of the pile and end the turn; on an empty pile, pass."""
    response.headers["Cache-Control"] = _NO_STORE
    await _authorize(db, principal, chatroom_id, send=True)
    await _enforce_write_rate_limit(principal)
    view = await ActivitiesFacade(db).draw_game(
        chatroom_id=chatroom_id, subject_id=principal.user_id, base_version=body.base_version
    )
    await db.commit()
    await dispatch_game_updated(chatroom_id, view.activation_id, view.version)
    await dispatch_game_turn(db, chatroom_id)
    return _state_out(view)
