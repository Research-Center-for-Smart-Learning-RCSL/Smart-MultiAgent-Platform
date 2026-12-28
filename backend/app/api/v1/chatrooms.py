"""`/api/workspaces/{id}/chatrooms` + `/api/chatrooms/*` — F.2 / §22.10."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Request, status
from loguru import logger
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.deps import PaginationParams, require_if_match
from app.api.v1.orchestration import ApprovalWithVotesOut, approval_with_votes_out
from contexts.agents.interfaces.facade import AgentsFacade
from contexts.conversation.application.access import (
    ensure_can_read,
    ensure_room_creator,
    is_moderator_roles,
    is_room_creator,
    resolve_room_access,
)
from contexts.conversation.application.chatroom_service import (
    ChatroomFlagsPatch,
    ChatroomService,
)
from contexts.conversation.domain.errors import (
    ChatroomNotFound,
    WorkspaceNotFound,
)
from contexts.conversation.domain.models import Chatroom, ChatroomAgentRole, ClassroomRole
from contexts.conversation.interfaces import room_channel
from contexts.conversation.interfaces.access import ensure_can_manage_guest_link
from contexts.conversation.interfaces.author_labels import prefer_guest_label
from contexts.conversation.interfaces.facade import (
    ChatroomAgentBubbleColor,
    ConversationFacade,
    can_manage_normal_binding_settings,
)
from contexts.identity.interfaces import user_channel
from contexts.identity.interfaces.facade import IdentityFacade
from contexts.orchestration.interfaces.facade import OrchestrationFacade
from contexts.tenancy.interfaces.facade import TenancyFacade
from shared_kernel.auth.context import RequestContext
from shared_kernel.auth.dependencies import (
    _raise_forbidden,
    current_context,
    current_principal,
    get_role_resolver,
)
from shared_kernel.auth.permissions import (
    Capability,
    Principal,
    Role,
    Scope,
    decide,
)
from shared_kernel.db.session import db_session
from shared_kernel.realtime.pubsub import Publisher

workspace_router = APIRouter(prefix="/api/workspaces", tags=["chatrooms"])
chatroom_router = APIRouter(prefix="/api/chatrooms", tags=["chatrooms"])

# Ceiling on one room's delegated activity allowlist ([R30.37]). See
# `AgentActivityControlIn.activity_type_ids` for why this is bounded at all.
_MAX_ACTIVITY_ALLOWLIST = 100

# Same reasoning for a room's Member Group bindings (§13.2a). A classroom binds
# one or a handful; a request naming hundreds is a mistake or an attack, and
# either way the write should be refused rather than performed.
_MAX_BOUND_GROUPS = 50

#: The room flags that are the **creator's** call rather than any
#: `RESOURCE_CREATE_EDIT` holder's ([R28.09], [R32.05]). Named once because
#: `patch_chatroom` consults it twice, in two different ways — as the "this patch
#: needs no capability at all" test and as the per-field creator gate — and the two
#: drifting apart is how a disclosure flag ends up demanding the wrong permission.
_DISCLOSURE_FIELDS: frozenset[str] = frozenset({"disclose_observers", "disclose_drafts"})


# --------------------------------------------------------------------------- #
# Schemas
# --------------------------------------------------------------------------- #


class ChatroomCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    allow_org_members: bool = False
    allow_project_members: bool = True
    allow_project_owners_only: bool = False
    allow_guest_links: bool = False
    # §13.2a. Mutually exclusive with allow_project_members (R13.04); the service
    # refuses the pair with 422 rather than silently correcting either one.
    allow_member_groups: bool = False


class ChatroomPatchIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    allow_org_members: bool | None = None
    allow_project_members: bool | None = None
    allow_project_owners_only: bool | None = None
    allow_guest_links: bool | None = None
    allow_member_groups: bool | None = None
    # R28.09 — creator-only (per-field gate in the handler; the capability
    # check above it covers the other fields).
    disclose_observers: bool | None = None
    # R32.05 — creator-only on exactly the same terms. Listed in
    # `_DISCLOSURE_FIELDS` below so the "disclosure-only patch needs no
    # RESOURCE_CREATE_EDIT" carve-out covers it without a second branch.
    disclose_drafts: bool | None = None


class ChatroomOut(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    name: str
    allow_org_members: bool
    allow_project_members: bool
    allow_project_owners_only: bool
    allow_guest_links: bool
    allow_member_groups: bool
    version: int
    created_at: str
    deleted_at: str | None
    created_by_user_id: uuid.UUID | None
    disclose_observers: bool
    # "You are notified that observers are enabled" — false whenever
    # disclosure is off, regardless of actual bindings (R28.09).
    observers_present: bool
    # §32. The same pair, for the same reason ([R32.05]): `disclose_drafts` is the
    # room's setting and `drafts_readable` is what a participant is actually told,
    # so it is false whenever disclosure is off regardless of any live grant. Which
    # agent holds the grant is never disclosed to a non-creator either way.
    disclose_drafts: bool
    drafts_readable: bool
    # Advisory only (R5.05): lets the client hide guest-forbidden controls
    # (export, settings, agent binding — docs/UI/07-conversation.md) rather than
    # offer a control that 403s. A pure guest holds a guest link but no
    # org/project role; every enforcement is still server-side.
    viewer_is_guest: bool = False
    # V-4 (R13.21/R13.23): may this viewer edit and delete other people's
    # messages here? Serialized because the client cannot re-derive it —
    # PROJECT_OWNER is granted to any org owner of the parent org with no
    # `project_members` row (R5.03), which no members-list lookup can see.
    is_moderator: bool = False


class GuestLinkOut(BaseModel):
    url: str
    chatroom_id: uuid.UUID
    guest_token: str


class AgentRef(BaseModel):
    agent_id: uuid.UUID
    # Response-side: populated only for the room creator (R28.10); the field
    # is dropped from serialization when None. Request-side (POST body):
    # optional, defaults to a normal binding.
    role: Literal["normal", "observer"] | None = None
    # Delegated activity control ([R30.37]), creator-only for exactly the reason
    # `role` is: a non-creator must not learn the room's delegation layout any more
    # than it learns its observer layout ([R28.10]). `None` means "you are not
    # told" and is dropped from serialization.
    #
    # **Response-side only.** This model doubles as the POST body, and
    # `add_chatroom_agent` reads neither field — granting is its own route, because
    # it is a different authority decision with a different gate. A bind that sends
    # them succeeds and grants nothing. Splitting the request model from the
    # response model is FU-6 of the delegated-activity-control dossier.
    may_control_activities: bool | None = None
    activity_type_allowlist: list[uuid.UUID] | None = None
    # Live draft reading ([R32.03]), creator-only for the same reason and on the
    # same response-only terms as the two fields above. A bind that sends it
    # succeeds and grants nothing; granting is its own route.
    may_read_drafts: bool | None = None
    may_read_canvas: bool | None = None
    may_write_canvas: bool | None = None
    # Response-side only: the agent's name, for every room reader. A guest cannot
    # read the project's agent-name list, and needs the name to label agent
    # messages and to @-mention the agent; the name is already on every message
    # the agent posts, so it discloses nothing the room did not.
    name: str | None = None
    # Response-side only; every reader sees normal bindings' appearance.
    bubble_color: ChatroomAgentBubbleColor | None = None
    # [R34.01], creator-only and response-side only, like the grants above.
    classroom_role: Literal["none", "teacher", "peer", "analyst"] | None = None
    # [R30.58], creator-only and response-side only; set through its own route.
    plays_games: bool | None = None


class AgentRolePatchIn(BaseModel):
    role: Literal["normal", "observer"]


class AgentClassroomRoleIn(BaseModel):
    classroom_role: Literal["none", "teacher", "peer", "analyst"]


class AgentAppearanceIn(BaseModel):
    # Required with no default, so clearing is an explicit `null`, never an omitted field.
    bubble_color: ChatroomAgentBubbleColor | None


class AgentGameSeatIn(BaseModel):
    """Seat or unseat one bound agent in this room's game rounds ([R30.58])."""

    plays_games: bool


class AgentDraftAccessIn(BaseModel):
    """Grant or revoke one bound agent's live-draft reading ([R32.03]).

    One field, deliberately. Its sibling ``AgentActivityControlIn`` carries an
    allowlist because activity control is authority over a *set* of worksheets the
    teacher chooses; draft reading has no such set. What a granted agent may
    actually read is decided per call by the activity type's own
    ``expose_payload_to_agent`` and by the platform payload policy ([R32.04]) — the
    same two gates a submitted payload passes. A list here would be a third gate to
    keep in step with those two, and the state where they disagreed would be a draft
    readable on looser terms than its own submission.
    """

    granted: bool


class AgentActivityControlIn(BaseModel):
    """Grant or revoke one bound agent's activity start/end authority ([R30.37]).

    ``activity_type_ids`` is required whenever ``granted`` is true and is validated
    against the room's project before anything is written — an unresolvable id is a
    422, never a silently dropped entry. On a revoke it is ignored: the stored
    allowlist is left in place so the teacher's selection survives a re-grant.
    """

    granted: bool
    # Bounded because every id costs a reachability query here AND another on
    # every turn of the granted agent (`activity_tools._resolve_allowed_types`),
    # so an oversized list is not a one-off cost but a permanent per-turn one on
    # an agent that may wake on every message. A project's type count is small;
    # this is a ceiling, not a working limit.
    activity_type_ids: list[uuid.UUID] = Field(default_factory=list, max_length=_MAX_ACTIVITY_ALLOWLIST)


class ChatroomMemberOut(BaseModel):
    user_id: uuid.UUID
    display_name: str | None
    # Decided by who the participant is, never by the name ([R13.33]). The two
    # guest kinds stay apart because only a session can be removed from a room.
    kind: Literal["member", "guest_session", "room_guest"]


class AgentLabelOut(BaseModel):
    agent_id: uuid.UUID
    name: str


def _to_out(
    r,
    *,
    has_observers: bool = False,
    has_draft_readers: bool = False,
    viewer_is_pure_guest: bool = False,
    is_moderator: bool = False,
) -> ChatroomOut:
    # O-8 (R28.02): guests are denied every observer surface — a pure guest
    # (guest link only, no project role) receives fail-closed neutral values,
    # indistinguishable from a room with disclosure off and no creator on
    # record, so the DTO is not an observer-existence oracle. `is_moderator`
    # is neutralised on the same path and for the same reason: a guest is
    # never a moderator, and the field must not become an oracle either.
    return ChatroomOut(
        id=r.id,
        workspace_id=r.workspace_id,
        name=r.name,
        allow_org_members=r.allow_org_members,
        allow_project_members=r.allow_project_members,
        allow_project_owners_only=r.allow_project_owners_only,
        allow_guest_links=r.allow_guest_links,
        allow_member_groups=r.allow_member_groups,
        version=r.version,
        created_at=r.created_at.isoformat(),
        deleted_at=r.deleted_at.isoformat() if r.deleted_at else None,
        created_by_user_id=None if viewer_is_pure_guest else r.created_by_user_id,
        disclose_observers=False if viewer_is_pure_guest else r.disclose_observers,
        observers_present=bool(not viewer_is_pure_guest and r.disclose_observers and has_observers),
        # §32's neutral value for a guest is the same one every non-creator gets:
        # `drafts_readable` is already false whenever disclosure is off, for
        # everyone. There is deliberately no *extra* guest suppression of the kind
        # `disclose_observers` carries above, and the two cases differ for a reason.
        # An observer is a surface a guest is denied entirely, so a neutral value
        # there hides something the guest has no stake in. A guest's own unsent text
        # is read on exactly the same terms as a member's (§8), so suppressing the
        # chip would withhold the disclosure from the person it is about. Either way
        # a guest learns nothing about *which* agent holds the grant ([R32.05]).
        disclose_drafts=r.disclose_drafts,
        drafts_readable=bool(r.disclose_drafts and has_draft_readers),
        viewer_is_guest=viewer_is_pure_guest,
        is_moderator=bool(not viewer_is_pure_guest and is_moderator),
    )


async def _project_id_for_workspace(
    db: AsyncSession,
    workspace_id: uuid.UUID,
) -> uuid.UUID:
    ws = await ConversationFacade(db).get_workspace(workspace_id)
    if ws is None:
        raise WorkspaceNotFound(str(workspace_id))
    return ws.project_id


async def _project_id_for_chatroom(
    db: AsyncSession,
    chatroom_id: uuid.UUID,
) -> uuid.UUID:
    facade = ConversationFacade(db)
    room = await facade.get_chatroom(chatroom_id)
    if room is None:
        raise ChatroomNotFound(str(chatroom_id))
    ws = await facade.get_workspace(room.workspace_id)
    if ws is None:
        raise WorkspaceNotFound(str(room.workspace_id))
    return ws.project_id


async def _emit_chatroom_updated(
    db: AsyncSession,
    chatroom_id: uuid.UUID,
    *,
    room_visible: bool,
    creator_user_id: uuid.UUID | None,
) -> None:
    """Tell live viewers of this room to re-read its DTO ([R28.09]).

    **The payload is the room id and nothing else**, because the room channel has
    no per-recipient filtering — ``_pubsub_fanin`` in
    ``shared_kernel/realtime/connection.py`` hands every frame to every
    subscriber, guests included. ``_to_out`` neutralises ``observers_present``,
    ``disclose_observers``, ``created_by_user_id`` and ``is_moderator`` for a pure
    guest, and it can only do that because it runs once per viewer. An ids-only
    "refetch me" preserves that: each client re-GETs and gets its own answer.

    **``room_visible`` is the second half of the same constraint, and it is about
    the frame's existence rather than its contents.** These frames are emitted
    only by writes to bindings and disclosure, so a viewer who receives one and
    then sees an unchanged DTO *and* an unchanged agent listing has learned that
    an **invisible** write happened — which, in a room with disclosure off, means
    an observer binding: the one fact [R28.10] and O-5 exist to withhold. The room
    channel is therefore used only when the write moved something a non-creator
    can actually see. When it did not, those viewers have nothing to refresh and
    the frame would be pure signal. Callers derive this from the room's own
    disclosure flags, which each already holds.

    The creator's other sessions are refreshed over their private user channel
    instead — the channel every ``observation.*`` event already uses, and the
    delivery F-10(c)'s two-tab reproduction actually needs. Its known limit is
    unchanged and recorded as FU-1: an admin or NULL-creator moderator who is not
    ``created_by_user_id`` receives no push and falls back to the 30s poll.

    **Commits first.** ``db_session`` owns the transaction and commits after the
    handler returns, so a frame published from the handler body would announce a
    write a later rollback could still undo. The dependency's trailing commit is a
    no-op on the now-clean session (see ``shared_kernel/db/session.py``).

    Transport failure is swallowed. The write is already durable here; raising
    would return 500 for a change that happened, which is a worse lie than a
    missed refresh, and the next reload reconciles. Same posture as
    ``emit_agent_finished_error``.
    """
    await db.commit()
    payload = {"chatroom_id": str(chatroom_id)}
    channels = [] if creator_user_id is None else [user_channel(creator_user_id)]
    if room_visible:
        channels.append(room_channel(chatroom_id))
    for channel in channels:
        try:
            await Publisher(channel).emit("chatroom.updated", payload)
        except Exception:
            # `opt(exception=True)` rather than a bare warning: this is the only
            # record that a viewer's refresh was lost, and "emit failed" with no
            # cause cannot be acted on.
            logger.bind(room_id=str(chatroom_id), channel=channel).opt(exception=True).warning(
                "chatroom.updated emit failed"
            )


async def _require_project_cap(
    db: AsyncSession,
    principal: Principal,
    project_id: uuid.UUID,
    capability: Capability,
) -> None:
    resolver = await get_role_resolver(db)
    decision = await decide(
        principal,
        capability,
        Scope(project_id=project_id),
        resolver,
    )
    if not decision.allowed:
        _raise_forbidden(decision.reason)


# --------------------------------------------------------------------------- #
# List + create under workspace
# --------------------------------------------------------------------------- #


@workspace_router.get("/{workspace_id}/chatrooms")
async def list_chatrooms(
    workspace_id: uuid.UUID = Path(...),
    pagination: PaginationParams = Depends(),
    principal: Principal = Depends(current_principal),
    db: AsyncSession = Depends(db_session),
) -> list[ChatroomOut]:
    project_id = await _project_id_for_workspace(db, workspace_id)
    # Holding a role in the parent project is the price of admission to the
    # listing at all; which rooms it then contains is the room ACL's answer, not
    # this check's. Admin bypasses both.
    moderator = principal.is_admin
    if not principal.is_admin:
        resolver = await get_role_resolver(db)
        roles = await resolver.roles_for(
            principal,
            Scope(project_id=project_id),
        )
        if not roles:
            _raise_forbidden("caller is not a member of the project")
        moderator = is_moderator_roles(roles)
    # R13.32 — enumeration follows confidentiality. This listing used to return
    # every live room in the workspace to anyone holding any role in the parent
    # project, which for an org-owned project is every member of the org
    # (R5.03). Names, all four access flags and observer presence leaked for
    # rooms the same caller was refused on open.
    #
    # Filtering happens before pagination, so `offset` counts visible rooms.
    visible = await ConversationFacade(db).visible_rooms_in_workspace(
        principal=principal,
        workspace_id=workspace_id,
    )
    rows = visible[pagination.offset : pagination.offset + pagination.limit]
    service = ChatroomService(db)
    room_ids = [r.id for r in rows]
    with_observers = await service.rooms_with_observers(room_ids)
    with_draft_readers = await service.rooms_with_draft_readers(room_ids)
    return [
        _to_out(
            r,
            has_observers=r.id in with_observers,
            has_draft_readers=r.id in with_draft_readers,
            is_moderator=moderator,
        )
        for r in rows
    ]


@workspace_router.post(
    "/{workspace_id}/chatrooms",
    status_code=status.HTTP_201_CREATED,
)
async def create_chatroom(
    body: ChatroomCreateIn,
    workspace_id: uuid.UUID = Path(...),
    ctx: RequestContext = Depends(current_context),
    principal: Principal = Depends(current_principal),
    db: AsyncSession = Depends(db_session),
) -> ChatroomOut:
    project_id = await _project_id_for_workspace(db, workspace_id)
    await _require_project_cap(db, principal, project_id, Capability.CHAT_CREATE)
    service = ChatroomService(db)
    room = await service.create(
        workspace_id=workspace_id,
        name=body.name,
        allow_org_members=body.allow_org_members,
        allow_project_members=body.allow_project_members,
        allow_project_owners_only=body.allow_project_owners_only,
        allow_guest_links=body.allow_guest_links,
        allow_member_groups=body.allow_member_groups,
        actor_user_id=principal.user_id,
        actor_ip=ctx.actor_ip,
        request_id=ctx.request_id,
    )
    # CHAT_CREATE is granted to exactly ORG_OWNER and PROJECT_OWNER
    # (permissions.py `_MATRIX`), which is precisely `is_moderator_roles`'
    # predicate — so clearing the gate above already proves the caller moderates
    # this room, and no second role lookup is needed. Without this the 201 body
    # said `is_moderator: false` while a GET one request later said true.
    return _to_out(room, is_moderator=True)


# --------------------------------------------------------------------------- #
# Chatroom-scoped routes
# --------------------------------------------------------------------------- #


@chatroom_router.get("/{chatroom_id}")
async def read_chatroom(
    chatroom_id: uuid.UUID = Path(...),
    principal: Principal = Depends(current_principal),
    db: AsyncSession = Depends(db_session),
) -> ChatroomOut:
    # The room read gate, so an anonymous guest reads its own room and a caller
    # the room's flags refuse learns nothing about it ([R13.32]).
    access = await resolve_room_access(db, principal=principal, chatroom_id=chatroom_id)
    ensure_can_read(access, is_admin=principal.is_admin)
    pure_guest = access.is_guest and not access.roles
    moderator = principal.is_admin or access.is_moderator
    room = access.chatroom
    service = ChatroomService(db)
    with_observers = await service.rooms_with_observers([chatroom_id])
    with_draft_readers = await service.rooms_with_draft_readers([chatroom_id])
    return _to_out(
        room,
        has_observers=chatroom_id in with_observers,
        has_draft_readers=chatroom_id in with_draft_readers,
        viewer_is_pure_guest=pure_guest,
        is_moderator=moderator,
    )


@chatroom_router.patch("/{chatroom_id}")
async def patch_chatroom(
    body: ChatroomPatchIn,
    chatroom_id: uuid.UUID = Path(...),
    if_match: str = Header(..., alias="If-Match"),
    ctx: RequestContext = Depends(current_context),
    principal: Principal = Depends(current_principal),
    db: AsyncSession = Depends(db_session),
) -> ChatroomOut:
    fields = set(body.model_dump(exclude_unset=True))
    # Collected for the response DTO as well as the gates: the caller's role
    # set here is whatever the branch below already had to resolve, so only
    # the plain-flags path pays for an extra lookup.
    roles: frozenset[Role]
    if fields and fields <= _DISCLOSURE_FIELDS:
        # O-6 (R28.09) / [R32.05]: a disclosure-only patch is the creator's call
        # and must not additionally demand RESOURCE_CREATE_EDIT — a creator
        # demoted below project owner keeps control of their room's disclosures.
        # A **subset** test rather than an exact-set one, so a patch naming either
        # disclosure flag, or both, takes this path; the earlier exact form would
        # have silently sent a `disclose_drafts`-only patch down the capability
        # branch and demanded a permission [R32.05] says it must not.
        access = await resolve_room_access(db, principal=principal, chatroom_id=chatroom_id)
        ensure_room_creator(access, principal=principal)
        roles = access.roles
    else:
        project_id = await _project_id_for_chatroom(db, chatroom_id)
        await _require_project_cap(
            db,
            principal,
            project_id,
            Capability.RESOURCE_CREATE_EDIT,
        )
        if fields & _DISCLOSURE_FIELDS:
            # R28.09 / R32.05: disclosure is the creator's call, not any
            # RESOURCE_CREATE_EDIT holder's — per-field gate on top of the
            # capability check above.
            access = await resolve_room_access(db, principal=principal, chatroom_id=chatroom_id)
            ensure_room_creator(access, principal=principal)
            roles = access.roles
        elif principal.is_admin:
            # The bypass below decides the answer, and the settings form now
            # sends one PATCH per toggle — no reason to pay for a resolution
            # whose result cannot change it.
            roles = frozenset()
        else:
            resolver = await get_role_resolver(db)
            roles = await resolver.roles_for(principal, Scope(project_id=project_id))
    moderator = principal.is_admin or is_moderator_roles(roles)
    expected = require_if_match(if_match)
    service = ChatroomService(db)
    room = await service.patch(
        chatroom_id=chatroom_id,
        expected_version=expected,
        patch=ChatroomFlagsPatch(**body.model_dump(exclude_unset=True)),
        actor_user_id=principal.user_id,
        actor_ip=ctx.actor_ip,
        request_id=ctx.request_id,
    )
    with_observers = await service.rooms_with_observers([chatroom_id])
    with_draft_readers = await service.rooms_with_draft_readers([chatroom_id])
    # The set the *service* will act on, which is not `fields`: a field explicitly
    # sent as JSON null is "set" for `exclude_unset` but `ChatroomService.patch`
    # skips it, and an all-null patch returns the row untouched without even
    # bumping `version`. Gating the emit on `fields` therefore announced a write
    # that never happened for `PATCH {"name": null}`. `fields` itself is left
    # alone because the two capability gates above key off it, and narrowing it
    # would move a null-valued disclosure patch onto the other authorization
    # branch.
    changed_fields = {k for k, v in body.model_dump(exclude_unset=True).items() if v is not None}
    if changed_fields:
        # Every field this route accepts moves something a viewer reads, so every
        # patch is announced. The emit was originally scoped to the disclosure
        # fields, which left a rename going stale on every live viewer (FU-7 of
        # the observer UI sweep).
        #
        # Room-visible unconditionally. Seven of the eight patchable fields —
        # `name` and the five access flags at `_to_out:233-238`, plus
        # `disclose_drafts` at `:254` — are copied straight through for every
        # viewer including a pure guest, so a frame for any of them is always
        # backed by an observable delta. The eighth, `disclose_observers`, *is*
        # viewer-conditioned (`:243` forces it false for a pure guest), so for
        # that one viewer a frame can carry no visible change. That is not new
        # here and it is not an oversight: it is the residual §9 of the dossier
        # analyses and accepts, and it is bounded — a guest learns only that the
        # setting was touched, not its direction and not whether an observer
        # exists. Widening the gate dilutes that signal rather than sharpening
        # it, because six more fields now produce the identical frame.
        #
        # A ninth field added to `ChatroomPatchIn` needs this paragraph re-run,
        # not assumed: the question is whether *that* field reaches a non-creator
        # and a pure guest, and `disclose_observers` is the standing proof that
        # the answer is not automatically yes.
        #
        # After `_to_out`'s inputs are read, not before: the commit inside the
        # emit ends this transaction, and `room` is a frozen dataclass rather
        # than a live ORM row, but the two service reads above still belong to
        # the request's own transaction.
        await _emit_chatroom_updated(
            db,
            chatroom_id,
            room_visible=True,
            creator_user_id=room.created_by_user_id,
        )
    return _to_out(
        room,
        has_observers=chatroom_id in with_observers,
        has_draft_readers=chatroom_id in with_draft_readers,
        is_moderator=moderator,
    )


class ChatroomMemberGroupsIn(BaseModel):
    # Bounded for the same reason the activity allowlist is: an unbounded list is
    # an unbounded write, and no room has a legitimate use for hundreds of groups.
    member_group_ids: list[uuid.UUID] = Field(default_factory=list, max_length=_MAX_BOUND_GROUPS)


class ChatroomMemberGroupsOut(BaseModel):
    member_group_ids: list[uuid.UUID]


async def _require_member_group_manage(
    db: AsyncSession,
    principal: Principal,
    project_id: uuid.UUID,
) -> None:
    """R13.31 — binding a group to a room is member management, not room editing."""
    await _require_project_cap(db, principal, project_id, Capability.PROJECT_MEMBER_MANAGE)


@chatroom_router.get("/{chatroom_id}/member-groups")
async def list_chatroom_member_groups(
    chatroom_id: uuid.UUID = Path(...),
    principal: Principal = Depends(current_principal),
    db: AsyncSession = Depends(db_session),
) -> ChatroomMemberGroupsOut:
    """This room's live Member Group bindings (R13.29).

    A binding whose group was since deleted is omitted. The stored row is left
    alone — the ACL already ignores it, and the repository deliberately does not
    read tenancy's `deleted_at` — but it must not be *reported*, because the
    settings UI sends this list straight back on the next edit and the PUT
    refuses a deleted id. Reading raw rows here wedged the picker permanently.
    """
    project_id = await _project_id_for_chatroom(db, chatroom_id)
    await _require_member_group_manage(db, principal, project_id)
    bound = await ChatroomService(db).bound_group_ids(chatroom_id)
    live = await TenancyFacade(db).live_member_group_ids(sorted(bound), project_id=project_id)
    return ChatroomMemberGroupsOut(member_group_ids=sorted(live))


@chatroom_router.put("/{chatroom_id}/member-groups")
async def set_chatroom_member_groups(
    body: ChatroomMemberGroupsIn,
    chatroom_id: uuid.UUID = Path(...),
    ctx: RequestContext = Depends(current_context),
    principal: Principal = Depends(current_principal),
    db: AsyncSession = Depends(db_session),
) -> ChatroomMemberGroupsOut:
    """Replace this room's Member Group bindings (R13.29).

    SEC: every id is checked to belong to **this room's** project before it is
    written. Without that, an owner of project A could bind a group from project B
    to a room in A and hand B's members a room they have no standing in — a
    cross-project grant assembled entirely out of ids the caller is allowed to
    know. The check reads the group rows rather than trusting the request.
    """
    project_id = await _project_id_for_chatroom(db, chatroom_id)
    await _require_member_group_manage(db, principal, project_id)

    requested = list(dict.fromkeys(body.member_group_ids))
    if requested:
        valid = await TenancyFacade(db).live_member_group_ids(requested, project_id=project_id)
        if set(requested) - valid:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="member group does not belong to this chatroom's project",
            )

    bound = await ChatroomService(db).set_bound_groups(
        chatroom_id=chatroom_id,
        group_ids=requested,
        actor_user_id=principal.user_id,
        actor_ip=ctx.actor_ip,
        request_id=ctx.request_id,
    )
    return ChatroomMemberGroupsOut(member_group_ids=sorted(bound))


@chatroom_router.delete(
    "/{chatroom_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
)
async def delete_chatroom(
    chatroom_id: uuid.UUID = Path(...),
    ctx: RequestContext = Depends(current_context),
    principal: Principal = Depends(current_principal),
    db: AsyncSession = Depends(db_session),
) -> None:
    project_id = await _project_id_for_chatroom(db, chatroom_id)
    await _require_project_cap(
        db,
        principal,
        project_id,
        Capability.RESOURCE_CREATE_EDIT,
    )

    from app.api.v1._graphrag_owner_cascade import (
        purge_owner_graph_configs_external,
        soft_delete_owner_graph_configs,
    )
    from contexts.knowledge.interfaces.facade import KnowledgeFacade

    # WS6 (R11.20/AC-10): soft-delete the room's owned Concept Map config(s) in the
    # same transaction so their external stores can be purged after commit — the
    # Neo4j/Qdrant data has no FK to the room and would otherwise orphan.
    configs = await soft_delete_owner_graph_configs(
        KnowledgeFacade(db),
        owner_kind="chatroom",
        owner_id=chatroom_id,
        actor_user_id=principal.user_id,
        actor_ip=ctx.actor_ip,
        request_id=ctx.request_id,
    )
    service = ChatroomService(db)
    await service.soft_delete(
        chatroom_id=chatroom_id,
        actor_user_id=principal.user_id,
        actor_ip=ctx.actor_ip,
        request_id=ctx.request_id,
    )
    # DOM-4: commit the room + config soft-deletes (and their audit rows) before
    # touching any external store.
    await db.commit()
    await purge_owner_graph_configs_external(
        db,
        configs=configs,
        actor_user_id=principal.user_id,
        actor_ip=ctx.actor_ip,
        request_id=ctx.request_id,
    )


# --------------------------------------------------------------------------- #
# Agents subresource
# --------------------------------------------------------------------------- #


@chatroom_router.get("/{chatroom_id}/agents", response_model_exclude_none=True)
async def list_chatroom_agents(
    chatroom_id: uuid.UUID = Path(...),
    pagination: PaginationParams = Depends(),
    principal: Principal = Depends(current_principal),
    db: AsyncSession = Depends(db_session),
) -> list[AgentRef]:
    # One fetch serves both the read gate and the creator check below.
    access = await resolve_room_access(db, principal=principal, chatroom_id=chatroom_id)
    # The room read gate, not "has a project role": a guest of this room may see
    # who it is talking to, and a member the room's flags refuse may not ([R13.32]).
    ensure_can_read(access, is_admin=principal.is_admin)
    # R28.10: only the creator sees observer bindings (and roles at all) — for
    # everyone else the response is shape-identical to the pre-observer API.
    creator = is_room_creator(access, principal=principal)
    service = ChatroomService(db)
    rows = list(await service.list_agents(chatroom_id))
    if not creator:
        rows = [r for r in rows if r.role is ChatroomAgentRole.NORMAL]
    rows = rows[pagination.offset : pagination.offset + pagination.limit]
    names = await AgentsFacade(db).agent_names([r.agent_id for r in rows])
    return [
        AgentRef(
            agent_id=r.agent_id,
            name=names.get(r.agent_id),
            bubble_color=r.bubble_color,
            role=r.role.value if creator else None,
            # [R30.37] / [R28.10]: the delegation layout is the creator's to see.
            # `None` for everyone else, which `response_model_exclude_none` drops,
            # so a non-creator's response is shape-identical to the pre-grant API.
            may_control_activities=r.may_control_activities if creator else None,
            activity_type_allowlist=list(r.activity_type_allowlist) if creator else None,
            # [R32.05]: *which* agent may read drafts is never disclosed to a
            # non-creator, even in a room whose participants are all told that some
            # agent can. The chip says "an agent here can read what you are typing";
            # this field would say which one, and that is the creator's to know.
            may_read_drafts=r.may_read_drafts if creator else None,
            may_read_canvas=r.may_read_canvas if creator else None,
            may_write_canvas=r.may_write_canvas if creator else None,
            classroom_role=r.classroom_role.value if creator else None,
            plays_games=r.plays_games if creator else None,
        )
        for r in rows
    ]


@chatroom_router.get("/{chatroom_id}/agent-labels")
async def list_chatroom_agent_labels(
    chatroom_id: uuid.UUID = Path(...),
    principal: Principal = Depends(current_principal),
    db: AsyncSession = Depends(db_session),
) -> list[AgentLabelOut]:
    """Names for the agents the room's history shows, bound or not, deleted or not.

    The bound list cannot serve history: it drops unbound agents, and observer
    bindings for anyone but the creator. This read names only ids already present
    in the room's live messages (authors, and the observer a release disclosed),
    so it neither enumerates the project's agents nor reveals an observer binding
    ([R28.10]). Gated like the messages it labels ([R13.32]). Ids with no stored
    name are omitted; the client labels them as an unknown agent.
    """
    access = await resolve_room_access(db, principal=principal, chatroom_id=chatroom_id)
    ensure_can_read(access, is_admin=principal.is_admin)
    ids = await ConversationFacade(db).agent_label_ids(chatroom_id)
    names = await AgentsFacade(db).agent_names(list(ids))
    return [AgentLabelOut(agent_id=aid, name=name) for aid, name in names.items()]


@chatroom_router.post(
    "/{chatroom_id}/agents",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
)
async def add_chatroom_agent(
    body: AgentRef,
    chatroom_id: uuid.UUID = Path(...),
    ctx: RequestContext = Depends(current_context),
    principal: Principal = Depends(current_principal),
    db: AsyncSession = Depends(db_session),
) -> None:
    project_id = await _project_id_for_chatroom(db, chatroom_id)
    await _require_project_cap(
        db,
        principal,
        project_id,
        Capability.RESOURCE_CREATE_EDIT,
    )
    # Agents are project-scoped; a chatroom may only bind agents from its own
    # project. The picker UI already filters to in-project agents, but guard the
    # raw endpoint too so a direct call cannot create a cross-project binding.
    agent = await AgentsFacade(db).get_agent(body.agent_id)
    if agent is None or agent.project_id != project_id:
        raise HTTPException(
            status_code=422,
            detail="agent does not belong to this chatroom's project",
        )
    role = ChatroomAgentRole(body.role) if body.role else ChatroomAgentRole.NORMAL
    access = await resolve_room_access(db, principal=principal, chatroom_id=chatroom_id)
    if role is ChatroomAgentRole.OBSERVER:
        # R28.02: only the creator may plant an observer — a non-creator
        # moderator would be binding an agent whose output they cannot read.
        ensure_room_creator(access, principal=principal)
    service = ChatroomService(db)
    await service.add_agent(
        chatroom_id=chatroom_id,
        agent_id=body.agent_id,
        actor_user_id=principal.user_id,
        actor_ip=ctx.actor_ip,
        role=role,
        request_id=ctx.request_id,
    )
    # F-1. A normal binding adds a row every viewer's agent listing shows, so it
    # is room-visible outright. An observer binding is filtered out of that
    # listing for non-creators ([R28.10]) and only reaches them at all through
    # `observers_present`, which `_to_out` forces false while disclosure is off —
    # so with disclosure off there is nothing for them to re-read, and a frame
    # would say "something you cannot see just happened".
    await _emit_chatroom_updated(
        db,
        chatroom_id,
        room_visible=role is ChatroomAgentRole.NORMAL or access.chatroom.disclose_observers,
        creator_user_id=access.chatroom.created_by_user_id,
    )


@chatroom_router.patch(
    "/{chatroom_id}/agents/{agent_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
)
async def patch_chatroom_agent_role(
    body: AgentRolePatchIn,
    chatroom_id: uuid.UUID = Path(...),
    agent_id: uuid.UUID = Path(...),
    ctx: RequestContext = Depends(current_context),
    principal: Principal = Depends(current_principal),
    db: AsyncSession = Depends(db_session),
) -> None:
    access = await resolve_room_access(db, principal=principal, chatroom_id=chatroom_id)
    ensure_room_creator(access, principal=principal)
    service = ChatroomService(db)
    changed = await service.set_agent_role(
        chatroom_id=chatroom_id,
        agent_id=agent_id,
        role=ChatroomAgentRole(body.role),
        actor_user_id=principal.user_id,
        actor_ip=ctx.actor_ip,
        request_id=ctx.request_id,
    )
    if not changed:
        # No such binding, so there is nothing to announce.
        raise HTTPException(status_code=404, detail="agent is not bound to this chatroom")
    # F-1: promoting to (or demoting from) `observer` moves `observers_present`.
    #
    # `changed` means "the binding exists and now holds this role", NOT "a row was
    # written": `set_agent_role` returns True without writing when the agent already
    # held the target role. Re-asserting a current role therefore emits, costing each
    # viewer two cached refetches of a room that did not move. Accepted rather than
    # narrowed — distinguishing the two needs a new return value from the service,
    # and the frame is idempotent, so the cost of the no-op is a refetch while the
    # cost of getting the distinction wrong is a missed disclosure update.
    #
    # Room-visible in both directions and independently of disclosure: a promotion
    # removes the agent from every non-creator's listing and a demotion puts it
    # back, so the change is one they can already see by reloading. Withholding
    # the frame here would not hide anything — it would only make their listing
    # stale.
    await _emit_chatroom_updated(
        db,
        chatroom_id,
        room_visible=True,
        creator_user_id=access.chatroom.created_by_user_id,
    )


@chatroom_router.patch(
    "/{chatroom_id}/agents/{agent_id}/classroom-role",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
)
async def patch_chatroom_agent_classroom_role(
    body: AgentClassroomRoleIn,
    chatroom_id: uuid.UUID = Path(...),
    agent_id: uuid.UUID = Path(...),
    ctx: RequestContext = Depends(current_context),
    principal: Principal = Depends(current_principal),
    db: AsyncSession = Depends(db_session),
) -> None:
    """Set a binding's classroom role ([R34.01]).

    Creator-gated like every other authority decision about this room's bindings:
    the role decides whose replies are held for review and who may notify whom.
    """
    access = await resolve_room_access(db, principal=principal, chatroom_id=chatroom_id)
    ensure_room_creator(access, principal=principal)
    result = await ConversationFacade(db).set_agent_classroom_role(
        chatroom_id=chatroom_id,
        agent_id=agent_id,
        classroom_role=ClassroomRole(body.classroom_role),
        actor_user_id=principal.user_id,
        actor_ip=ctx.actor_ip,
        request_id=ctx.request_id,
    )
    if result == "not_bound":
        raise HTTPException(status_code=404, detail="agent is not bound to this chatroom")
    if result == "mismatch":
        raise HTTPException(
            status_code=422,
            detail="teacher and peer need a normal binding; analyst needs an observer binding",
        )
    if result == "teacher_taken":
        raise HTTPException(status_code=409, detail="this chatroom already has a teacher agent")
    if result == "written":
        await _emit_chatroom_updated(
            db, chatroom_id, room_visible=False, creator_user_id=access.chatroom.created_by_user_id
        )


@chatroom_router.patch(
    "/{chatroom_id}/agents/{agent_id}/appearance",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
)
async def patch_chatroom_agent_appearance(
    body: AgentAppearanceIn,
    chatroom_id: uuid.UUID = Path(...),
    agent_id: uuid.UUID = Path(...),
    ctx: RequestContext = Depends(current_context),
    principal: Principal = Depends(current_principal),
    db: AsyncSession = Depends(db_session),
) -> None:
    access = await resolve_room_access(db, principal=principal, chatroom_id=chatroom_id)
    ensure_can_read(access, is_admin=principal.is_admin)
    facade = ConversationFacade(db)
    if not can_manage_normal_binding_settings(access, principal=principal, observer_binding=False):
        raise HTTPException(status_code=403, detail="cannot manage this binding's appearance")
    result = await facade.set_agent_bubble_color(
        chatroom_id=chatroom_id,
        agent_id=agent_id,
        color=body.bubble_color,
        actor_user_id=principal.user_id,
        actor_ip=ctx.actor_ip,
        request_id=ctx.request_id,
    )
    if result == "not_bound":
        raise HTTPException(status_code=404, detail="agent is not bound to this chatroom")
    if result == "observer":
        if not is_room_creator(access, principal=principal):
            raise HTTPException(status_code=404, detail="agent is not bound to this chatroom")
        raise HTTPException(status_code=409, detail="observer bindings cannot have a bubble colour")
    if result == "written":
        await _emit_chatroom_updated(
            db, chatroom_id, room_visible=True, creator_user_id=access.chatroom.created_by_user_id
        )


@chatroom_router.patch(
    "/{chatroom_id}/agents/{agent_id}/activity-control",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
)
async def patch_chatroom_agent_activity_control(
    body: AgentActivityControlIn,
    chatroom_id: uuid.UUID = Path(...),
    agent_id: uuid.UUID = Path(...),
    ctx: RequestContext = Depends(current_context),
    principal: Principal = Depends(current_principal),
    db: AsyncSession = Depends(db_session),
) -> None:
    """Delegate activity start/end authority in this room to a bound agent ([R30.37]).

    ``ensure_room_creator``, matching every other authority decision about this
    room's bindings — and matching the gate on starting a round itself, which is
    the authority being handed out. Nobody who cannot start an activity may grant
    the power to.

    Every type id is resolved for the room's own project before anything is
    written. That check has to live here: the conversation context stores the
    allowlist but cannot see an activity type ([R30.05]), so the route is the only
    layer that can perform it — the same shape as ``_assert_mcp_binding_in_project``
    in ``activities.py``. Resolving before writing is what keeps a cross-project or
    deleted id a 422 rather than a stored id that quietly resolves to nothing later.
    """
    access = await resolve_room_access(db, principal=principal, chatroom_id=chatroom_id)
    ensure_room_creator(access, principal=principal)
    if body.granted:
        # Mirrors ck_chatroom_agents_activity_grant: authority over nothing still
        # reads as authority in every listing, so it is refused at both ends.
        if not body.activity_type_ids:
            raise HTTPException(
                status_code=422,
                detail="activity_type_ids must name at least one type when granted is true",
            )
        await _assert_activity_types_in_project(db, access.project_id, body.activity_type_ids)
    written = await ConversationFacade(db).set_agent_activity_grant(
        chatroom_id=chatroom_id,
        agent_id=agent_id,
        granted=body.granted,
        activity_type_ids=body.activity_type_ids,
        actor_user_id=principal.user_id,
        actor_ip=ctx.actor_ip,
        request_id=ctx.request_id,
    )
    if not written:
        raise HTTPException(status_code=404, detail="agent is not bound to this chatroom")
    # FU-11: the creator's other sessions, and deliberately never the room.
    #
    # `room_visible=False` is a constant here rather than a disclosure-flag
    # expression like the draft-access route's, because there is no flag that
    # could ever make this write visible. `list_chatroom_agents` serialises
    # `may_control_activities` and `activity_type_allowlist` as `None` for a
    # non-creator and the route is `response_model_exclude_none`, so the fields
    # are absent from their response entirely; neither is on `ChatroomOut`. A
    # non-creator receiving this frame would re-read an unchanged DTO *and* an
    # unchanged listing, which is the invisible-write signal `_emit_chatroom_updated`
    # documents. This is not a dead parameter — it is the same rule the other
    # sites apply, reaching a constant answer.
    await _emit_chatroom_updated(
        db,
        chatroom_id,
        room_visible=False,
        creator_user_id=access.chatroom.created_by_user_id,
    )


@chatroom_router.patch(
    "/{chatroom_id}/agents/{agent_id}/game-seat",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
)
async def patch_chatroom_agent_game_seat(
    body: AgentGameSeatIn,
    chatroom_id: uuid.UUID = Path(...),
    agent_id: uuid.UUID = Path(...),
    ctx: RequestContext = Depends(current_context),
    principal: Principal = Depends(current_principal),
    db: AsyncSession = Depends(db_session),
) -> None:
    """Seat a bound agent in this room's game rounds ([R30.58]).

    Creator-gated like every other decision about this room's bindings. Its own
    route, like ``draft-access``, so the audit trail carries one action per
    decision. A round already running keeps its roster.
    """
    access = await resolve_room_access(db, principal=principal, chatroom_id=chatroom_id)
    ensure_room_creator(access, principal=principal)
    result = await ConversationFacade(db).set_agent_game_seat(
        chatroom_id=chatroom_id,
        agent_id=agent_id,
        plays=body.plays_games,
        actor_user_id=principal.user_id,
        actor_ip=ctx.actor_ip,
        request_id=ctx.request_id,
    )
    if result == "not_bound":
        raise HTTPException(status_code=404, detail="agent is not bound to this chatroom")
    if result == "observer":
        raise HTTPException(status_code=422, detail="an observer binding cannot take a game seat")
    if result == "written":
        await _emit_chatroom_updated(
            db, chatroom_id, room_visible=False, creator_user_id=access.chatroom.created_by_user_id
        )


@chatroom_router.patch(
    "/{chatroom_id}/agents/{agent_id}/draft-access",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
)
async def patch_chatroom_agent_draft_access(
    body: AgentDraftAccessIn,
    chatroom_id: uuid.UUID = Path(...),
    agent_id: uuid.UUID = Path(...),
    ctx: RequestContext = Depends(current_context),
    principal: Principal = Depends(current_principal),
    db: AsyncSession = Depends(db_session),
) -> None:
    """Let one bound agent read this room's unsent text ([R32.03]).

    ``ensure_room_creator``, matching every other authority decision about this
    room's bindings. It is the strictest gate available and this is the surface that
    most deserves it: what is being handed out is the ability to read text the people
    in this room have not chosen to send.

    **Its own route rather than a field on the role patch**, for the reason
    ``activity-control`` is: a different authority with a different meaning, so the
    audit trail carries one action per decision and a role change cannot silently
    carry a grant along with it.

    Unlike ``activity-control`` there is nothing to validate before writing — no
    allowlist, no cross-context resolution — because the read-time gates in
    ``draft_tools`` are what bound this authority ([R32.04]). A grant is therefore
    exactly as narrow as the room's own activity types already are.
    """
    access = await resolve_room_access(db, principal=principal, chatroom_id=chatroom_id)
    ensure_room_creator(access, principal=principal)
    written = await ConversationFacade(db).set_agent_draft_grant(
        chatroom_id=chatroom_id,
        agent_id=agent_id,
        granted=body.granted,
        actor_user_id=principal.user_id,
        actor_ip=ctx.actor_ip,
        request_id=ctx.request_id,
    )
    if not written:
        raise HTTPException(status_code=404, detail="agent is not bound to this chatroom")
    # `drafts_readable` on the room DTO just changed for every participant: it is
    # `disclose_drafts AND has_draft_readers`, and this route moves the second term
    # ([R32.05]). Without this the pair is half-fresh — `patch_chatroom` refreshes
    # the chip when the disclosure flips, and granting the reading itself would not.
    #
    # Room-visible only while drafts are disclosed, for the reason the observer
    # sites are gated: `drafts_readable` is `disclose_drafts AND has_draft_readers`,
    # so with the disclosure off this write moves nothing a participant can see and
    # the frame would announce an invisible grant. *Which* agent holds it is never
    # disclosed either way ([R32.05]).
    await _emit_chatroom_updated(
        db,
        chatroom_id,
        room_visible=access.chatroom.disclose_drafts,
        creator_user_id=access.chatroom.created_by_user_id,
    )


class AgentCanvasAccessIn(BaseModel):
    """Grant or revoke one bound agent's canvas reading ([R13.47])."""

    granted: bool


@chatroom_router.patch(
    "/{chatroom_id}/agents/{agent_id}/canvas-access",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
)
async def patch_chatroom_agent_canvas_access(
    body: AgentCanvasAccessIn,
    chatroom_id: uuid.UUID = Path(...),
    agent_id: uuid.UUID = Path(...),
    ctx: RequestContext = Depends(current_context),
    principal: Principal = Depends(current_principal),
    db: AsyncSession = Depends(db_session),
) -> None:
    """Let one bound agent read this room's canvas content ([R13.47])."""
    access = await resolve_room_access(db, principal=principal, chatroom_id=chatroom_id)
    ensure_room_creator(access, principal=principal)
    written = await ConversationFacade(db).set_agent_canvas_grant(
        chatroom_id=chatroom_id,
        agent_id=agent_id,
        granted=body.granted,
        actor_user_id=principal.user_id,
        actor_ip=ctx.actor_ip,
        request_id=ctx.request_id,
    )
    if not written:
        raise HTTPException(status_code=404, detail="agent is not bound to this chatroom")
    await _emit_chatroom_updated(
        db,
        chatroom_id,
        room_visible=False,
        creator_user_id=access.chatroom.created_by_user_id,
    )


class AgentCanvasWriteAccessIn(BaseModel):
    """Grant or revoke one bound agent's canvas writing ([R13.56])."""

    granted: bool


@chatroom_router.patch(
    "/{chatroom_id}/agents/{agent_id}/canvas-write-access",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
)
async def patch_chatroom_agent_canvas_write_access(
    body: AgentCanvasWriteAccessIn,
    chatroom_id: uuid.UUID = Path(...),
    agent_id: uuid.UUID = Path(...),
    ctx: RequestContext = Depends(current_context),
    principal: Principal = Depends(current_principal),
    db: AsyncSession = Depends(db_session),
) -> None:
    """Let one bound agent write to this room's canvas ([R13.56])."""
    access = await resolve_room_access(db, principal=principal, chatroom_id=chatroom_id)
    ensure_room_creator(access, principal=principal)
    written = await ConversationFacade(db).set_agent_canvas_write_grant(
        chatroom_id=chatroom_id,
        agent_id=agent_id,
        granted=body.granted,
        actor_user_id=principal.user_id,
        actor_ip=ctx.actor_ip,
        request_id=ctx.request_id,
    )
    if not written:
        raise HTTPException(status_code=404, detail="agent is not bound to this chatroom")
    await _emit_chatroom_updated(
        db,
        chatroom_id,
        room_visible=False,
        creator_user_id=access.chatroom.created_by_user_id,
    )


async def _assert_activity_types_in_project(
    db: AsyncSession, project_id: uuid.UUID, type_ids: list[uuid.UUID]
) -> None:
    """Refuse a grant naming a type this room's project may not use ([R30.33]).

    Duplicates are collapsed first so a list repeating one id costs one lookup.
    Every refusal is the same 422 with the same detail, whatever the reason the id
    did not resolve — missing, soft-deleted, another project's, or a platform type
    this project never opted into — because ``resolve_reachable_type`` deliberately
    collapses those four, and re-separating them here would rebuild the
    cross-tenant enumeration oracle it exists to prevent.
    """
    from contexts.activities.domain.errors import ActivityTypeNotFound
    from contexts.activities.interfaces.facade import ActivitiesFacade

    facade = ActivitiesFacade(db)
    for type_id in dict.fromkeys(type_ids):
        try:
            await facade.resolve_type_for_project(project_id=project_id, activity_type_id=type_id)
        except ActivityTypeNotFound:
            raise HTTPException(
                status_code=422,
                detail="activity type is not usable in this chatroom's project",
            ) from None


@chatroom_router.delete(
    "/{chatroom_id}/agents/{agent_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
)
async def remove_chatroom_agent(
    chatroom_id: uuid.UUID = Path(...),
    agent_id: uuid.UUID = Path(...),
    ctx: RequestContext = Depends(current_context),
    principal: Principal = Depends(current_principal),
    db: AsyncSession = Depends(db_session),
) -> None:
    project_id = await _project_id_for_chatroom(db, chatroom_id)
    await _require_project_cap(
        db,
        principal,
        project_id,
        Capability.RESOURCE_CREATE_EDIT,
    )
    # O-5 (R28.02/R28.09/R28.10): unbinding an observer is creator-only, like
    # binding and role change. A non-creator moderator's unbind is scoped to
    # normal bindings, so an observer target is a silent no-op that returns the
    # same 204 as any other unbind — never a 403 that would out a hidden
    # observer, and the role-scoped delete closes the read-then-delete race.
    access = await resolve_room_access(db, principal=principal, chatroom_id=chatroom_id)
    creator = is_room_creator(access, principal=principal)
    # F-1's room-visibility decision, and the one place it interacts with O-5.
    #
    # For a **creator**, read the binding's role first: unbinding a normal agent
    # removes a row every viewer sees, while unbinding an observer is invisible to
    # them unless disclosure is on, and emitting anyway would announce a write
    # they cannot account for.
    #
    # For a **non-creator** the removal is role-scoped, so an observer target is a
    # silent no-op. Here the frame must NOT depend on the target's role at all:
    # if it did, its presence or absence would answer "was that agent an
    # observer?" — precisely the oracle the silent 204 exists to prevent. Emitting
    # unconditionally keeps it a constant. The cost is a spurious refetch on a
    # no-op the caller triggered themselves; the same frame already follows any
    # unbind of an agent that was never bound, so it carries no new information.
    room_visible = True
    if creator:
        role_before = await ConversationFacade(db).agent_role_in_chatroom(
            chatroom_id=chatroom_id,
            agent_id=agent_id,
        )
        room_visible = role_before is not ChatroomAgentRole.OBSERVER or access.chatroom.disclose_observers
    service = ChatroomService(db)
    await service.remove_agent(
        chatroom_id=chatroom_id,
        agent_id=agent_id,
        actor_user_id=principal.user_id,
        actor_ip=ctx.actor_ip,
        request_id=ctx.request_id,
        restrict_to_normal=not creator,
    )
    await _emit_chatroom_updated(
        db,
        chatroom_id,
        room_visible=room_visible,
        creator_user_id=access.chatroom.created_by_user_id,
    )


# --------------------------------------------------------------------------- #
# Members — human author roster for resolving chat-message display names
# --------------------------------------------------------------------------- #


@chatroom_router.get("/{chatroom_id}/members")
async def list_chatroom_members(
    chatroom_id: uuid.UUID = Path(...),
    principal: Principal = Depends(current_principal),
    db: AsyncSession = Depends(db_session),
) -> list[ChatroomMemberOut]:
    """Resolve human participants to display names so the client can label
    message authors (REST history + live WS messages share one map).

    Only ``user_id``, ``display_name`` and ``kind`` are returned — never email — so a room
    member (including a guest) cannot harvest other participants' login
    identifiers. The id set is the union of distinct human message authors,
    enrolled registered guests, everyone currently present, and the room's
    anonymous guest sessions; a registered guest's per-room display name takes
    precedence over their account display name. Present users are named because a
    reader who never posts is otherwise shown as an id in the participant list and
    typing indicator; presence holds only principals that passed this same gate.
    Names left unset resolve to ``null`` and the client falls back to a short id.
    Gated like the messages it labels ([R13.32]).

    ``kind`` marks guest identities ([R13.33]): every anonymous session, and a
    registered guest holding no role in the room's project.
    """
    access = await resolve_room_access(db, principal=principal, chatroom_id=chatroom_id)
    ensure_can_read(access, is_admin=principal.is_admin)
    conv = ConversationFacade(db)
    guests = await conv.room_guests(chatroom_id, project_id=access.project_id)
    sender_ids = await conv.distinct_user_sender_ids(chatroom_id)
    present_ids = set(await conv.present_user_ids(chatroom_id)) - set(guests.sessions)
    known_ids = sender_ids | set(guests.registered)
    account_names = await IdentityFacade(db).get_display_names(list(known_ids | present_ids))
    # A present id with no user row is a guest session outside `guests.sessions`
    # (past its listing cap, or ended with its socket still open); listing it here
    # would mark it a member, so it stays unlisted as it was before presence counted.
    all_ids = known_ids | (present_ids & account_names.keys())
    members = [
        ChatroomMemberOut(
            user_id=uid,
            display_name=prefer_guest_label(guests.registered.get(uid), account_names.get(uid)),
            kind="room_guest" if uid in guests.unaffiliated else "member",
        )
        for uid in all_ids
    ]
    # Session ids and user ids are independent random UUIDs, so the two sets
    # cannot collide; the session's name needs no identity lookup.
    members.extend(
        ChatroomMemberOut(user_id=sid, display_name=name, kind="guest_session")
        for sid, name in guests.sessions.items()
    )
    return members


# --------------------------------------------------------------------------- #
# Guest link — R13.05–R13.07
# --------------------------------------------------------------------------- #


@chatroom_router.get("/{chatroom_id}/guest-link")
async def read_guest_link(
    request: Request,
    chatroom_id: uuid.UUID = Path(...),
    principal: Principal = Depends(current_principal),
    db: AsyncSession = Depends(db_session),
) -> GuestLinkOut:
    room = await _require_guest_moderator(db, principal, chatroom_id)
    return _guest_link_out(request, room)


# --------------------------------------------------------------------------- #
# Guest moderation — R13.07a (remove / ban / unban) and R6.12 (link rotation).
# Gated, like reading the link, by matrix row 18 on the room's resolved roles.
# --------------------------------------------------------------------------- #


class GuestRemoveIn(BaseModel):
    ban: bool = False


class GuestBanOut(BaseModel):
    id: uuid.UUID
    display_name: str
    created_at: datetime


async def _require_guest_moderator(
    db: AsyncSession, principal: Principal, chatroom_id: uuid.UUID
) -> Chatroom:
    """The room, once the caller holds row 18 on it. One gate for every guest-link
    surface, so reading the link and changing it cannot drift apart."""
    access = await resolve_room_access(db, principal=principal, chatroom_id=chatroom_id)
    ensure_can_manage_guest_link(access, principal=principal)
    return access.chatroom


def _guest_link_out(request: Request, room: Chatroom) -> GuestLinkOut:
    base = f"{request.url.scheme}://{request.url.netloc}"
    return GuestLinkOut(
        url=f"{base}/g/{room.id}/{room.guest_token}", chatroom_id=room.id, guest_token=room.guest_token
    )


async def _emit_guests_removed(
    db: AsyncSession, chatroom_id: uuid.UUID, guest_session_ids: Sequence[uuid.UUID]
) -> None:
    """Commit, then tell the room which sessions ended ([R13.07a]).

    Ids only, like every room-channel frame: the channel has no per-recipient
    filtering, and only each named session's own client acts on it. No roster
    frame: a removed session keeps labelling its messages, so the roster is
    unchanged. Transport failure is swallowed: the removal is durable and the
    socket watchdog closes the guest's sockets within a window, so a lost frame
    only delays the banner.
    """
    await db.commit()
    for session_id in guest_session_ids:
        try:
            await Publisher(room_channel(chatroom_id)).emit(
                "chatroom.guest_removed",
                {"chatroom_id": str(chatroom_id), "guest_session_id": str(session_id)},
            )
        except Exception:
            logger.bind(room_id=str(chatroom_id)).opt(exception=True).warning(
                "chatroom.guest_removed emit failed"
            )


@chatroom_router.post(
    "/{chatroom_id}/guests/{guest_session_id}/remove",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
)
async def remove_guest(
    body: GuestRemoveIn,
    chatroom_id: uuid.UUID = Path(...),
    guest_session_id: uuid.UUID = Path(...),
    ctx: RequestContext = Depends(current_context),
    principal: Principal = Depends(current_principal),
    db: AsyncSession = Depends(db_session),
) -> None:
    await _require_guest_moderator(db, principal, chatroom_id)
    result = await ConversationFacade(db).remove_guest(
        chatroom_id=chatroom_id,
        guest_session_id=guest_session_id,
        ban=body.ban,
        actor_user_id=principal.user_id,
        remote_ip=ctx.actor_ip,
        request_id=ctx.request_id,
    )
    if result.removed_session_ids:
        await _emit_guests_removed(db, chatroom_id, result.removed_session_ids)


@chatroom_router.get("/{chatroom_id}/guest-bans")
async def list_guest_bans(
    chatroom_id: uuid.UUID = Path(...),
    principal: Principal = Depends(current_principal),
    db: AsyncSession = Depends(db_session),
) -> list[GuestBanOut]:
    await _require_guest_moderator(db, principal, chatroom_id)
    bans = await ConversationFacade(db).list_guest_bans(chatroom_id)
    return [GuestBanOut(id=b.id, display_name=b.display_name, created_at=b.created_at) for b in bans]


@chatroom_router.delete(
    "/{chatroom_id}/guest-bans/{ban_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
)
async def unban_guest(
    chatroom_id: uuid.UUID = Path(...),
    ban_id: uuid.UUID = Path(...),
    ctx: RequestContext = Depends(current_context),
    principal: Principal = Depends(current_principal),
    db: AsyncSession = Depends(db_session),
) -> None:
    await _require_guest_moderator(db, principal, chatroom_id)
    await ConversationFacade(db).unban_guest(
        chatroom_id=chatroom_id,
        ban_id=ban_id,
        actor_user_id=principal.user_id,
        remote_ip=ctx.actor_ip,
        request_id=ctx.request_id,
    )


@chatroom_router.post("/{chatroom_id}/guest-link/rotate")
async def rotate_guest_link(
    request: Request,
    chatroom_id: uuid.UUID = Path(...),
    ctx: RequestContext = Depends(current_context),
    principal: Principal = Depends(current_principal),
    db: AsyncSession = Depends(db_session),
) -> GuestLinkOut:
    await _require_guest_moderator(db, principal, chatroom_id)
    room = await ConversationFacade(db).rotate_guest_link(
        chatroom_id=chatroom_id,
        actor_user_id=principal.user_id,
        remote_ip=ctx.actor_ip,
        request_id=ctx.request_id,
    )
    # No room frame: nothing a viewer's room DTO carries changed, so one would
    # only signal an invisible write. The link reaches the caller in the response.
    return _guest_link_out(request, room)


# --------------------------------------------------------------------------- #
# /compact slash command — G.10
# --------------------------------------------------------------------------- #


@chatroom_router.post(
    "/{chatroom_id}/compact",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Force context compaction for active agents in this room (G.10)",
)
async def compact_chatroom(
    chatroom_id: uuid.UUID = Path(...),
    principal: Principal = Depends(current_principal),
    db: AsyncSession = Depends(db_session),
) -> dict[str, str]:
    """Trigger an immediate compaction pass for the room.

    Records a one-shot intent flag (K.2): the next agent turn in this room
    reads + clears it and forces a compaction pass before its provider call
    (``turn_engine._consume_compact_flag``). Returns 202 so the frontend slash
    command completes immediately.
    """
    project_id = await _project_id_for_chatroom(db, chatroom_id)
    await _require_project_cap(db, principal, project_id, Capability.CHAT_SEND)
    service = ChatroomService(db)
    await service.request_compaction(chatroom_id)
    return {"status": "accepted", "chatroom_id": str(chatroom_id)}


# --------------------------------------------------------------------------- #
# Presence snapshot — FIX-05
# --------------------------------------------------------------------------- #


class PresenceOut(BaseModel):
    user_ids: list[str]


@chatroom_router.get(
    "/{chatroom_id}/presence",
    summary="Snapshot of users currently present via WebSocket",
)
async def get_chatroom_presence(
    chatroom_id: uuid.UUID = Path(...),
    principal: Principal = Depends(current_principal),
    db: AsyncSession = Depends(db_session),
) -> PresenceOut:
    from contexts.conversation.application.access import (
        ensure_can_read,
        resolve_room_access,
    )
    from contexts.conversation.interfaces import PresenceTracker

    access = await resolve_room_access(db, principal=principal, chatroom_id=chatroom_id)
    ensure_can_read(access, is_admin=principal.is_admin)
    members = await PresenceTracker().list_room(chatroom_id)
    return PresenceOut(user_ids=[str(uid) for uid in members])


# --------------------------------------------------------------------------- #
# Approvals read side — F-13
# --------------------------------------------------------------------------- #


@chatroom_router.get(
    "/{chatroom_id}/approvals",
    summary="List approval gates raised in a chatroom",
)
async def list_chatroom_approvals(
    chatroom_id: uuid.UUID = Path(...),
    pagination: PaginationParams = Depends(),
    principal: Principal = Depends(current_principal),
    db: AsyncSession = Depends(db_session),
) -> list[ApprovalWithVotesOut]:
    """Room-scoped read side for F-13: the connect-time client reconcile fetches
    this list to discover an approval gate whose `approval.requested` WS frame
    was missed while disconnected. Gated the same way as every other room read
    (`resolve_room_access` + `ensure_can_read`), not by project membership --
    the room is the resource here, and a platform admin passes `ensure_can_read`
    the same way every other room read already does. Rows created before the
    `chatroom_id` column existed are simply absent, not an error (Q-4 of the
    task dossier: no backfill)."""
    access = await resolve_room_access(db, principal=principal, chatroom_id=chatroom_id)
    ensure_can_read(access, is_admin=principal.is_admin)
    orchestration = OrchestrationFacade(db)
    paired = await orchestration.list_approvals_for_chatroom_with_votes(chatroom_id)
    paired = paired[pagination.offset : pagination.offset + pagination.limit]
    return [approval_with_votes_out(a, votes) for a, votes in paired]


__all__ = ["chatroom_router", "workspace_router"]
