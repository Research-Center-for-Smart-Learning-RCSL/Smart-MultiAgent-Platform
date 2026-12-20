"""Realtime dispatches for the activation lifecycle.

Moved here from ``app/api/v1/activities.py`` when delegated activity control
([R30.37]) gave the agent runtime a second way to start and end a round: the two
events have to be published identically whichever path produced them, and the turn
engine cannot import a route module. Both need only ``Publisher`` plus the two
channel helpers, and ``room_channel``/``user_channel`` are already exported from
their contexts' ``interfaces`` packages, so the move adds no cross-context edge.

Every function here is **post-commit and best-effort**: the write is already durable
by the time one is called, so neither a stale read nor a Redis hiccup may surface as
a failed request or a failed turn. Each reports its own failure and returns.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from contexts.activities.domain.game import public_rules
from contexts.activities.domain.models import (
    ActivationNotice,
    ActivityActivation,
    ActivityType,
    GroupProposalTally,
    ProposalStatus,
)
from contexts.activities.infrastructure.channels import project_channel
from contexts.conversation.interfaces import room_channel
from contexts.identity.interfaces import user_channel
from shared_kernel.realtime.pubsub import Publisher

if TYPE_CHECKING:
    from contexts.activities.interfaces.facade import ActivitiesFacade

_log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class InitiatingAgent:
    """The agent to name as a round's initiator, when it may be named at all.

    A single optional value rather than two loose fields, because whether to
    disclose the agent is **one decision** and both fields must follow it. The
    caller owns that decision and passes ``None`` to withhold.

    Withholding is not hypothetical. An ``observer`` binding is deliberately
    invisible to everyone but the room creator ([R28.02], [R28.10]) — it is
    filtered out of a non-creator's agent roster, and ``disclose_observers``
    exists so a room can decide whether the class is even told one is present. An
    observer sends no messages, so unlike a ``normal`` agent it has no other way
    of becoming known; naming it here would be the one channel that outs it.

    ``name`` may still be ``None`` for a disclosable agent whose name lookup
    failed or that has since been deleted — that is a different thing from
    "do not disclose", which is why it is nested rather than parallel.
    """

    agent_id: uuid.UUID
    name: str | None


def activity_type_public_payload(activity_type: ActivityType) -> dict[str, Any]:
    """The participant rendering contract as a JSON-ready dict ([R30.26]).

    Identity, key, display name, payload schema and the consent fraction — never
    ``validator_config``, which is confidential to Project Owners ([R30.25]).
    ``group_config`` is on the other side of that line by Q-3: a participant is
    asked to vote against the threshold it carries, so it is theirs to see. So are
    the rules of a game type: the board is chosen by their presence and the rules
    are shown on it, while the lexicon key and the deal sizes are not.

    The single authority for this projection. ``ActivityTypePublicOut`` in the route
    layer is constructed **from** this dict rather than beside it, so the HTTP
    response and the realtime payload cannot drift into carrying different fields;
    adding a field here without adding it there is a Pydantic error at the route.
    """
    return {
        "id": str(activity_type.id),
        "key": activity_type.key,
        "name": activity_type.name,
        "payload_schema": activity_type.payload_schema,
        "group_config": activity_type.group_config,
        "game": public_rules(activity_type.game_config),
    }


async def dispatch_activation_notice(notice: ActivationNotice) -> None:
    """Publish an activation's room message and tell the wake-up system ([R30.45]).

    The row is an ordinary system message to clients, so it goes out as
    ``message.created``; to the wake-up system it is a stage change, not a message
    agents wait on, so it re-arms the silence clock and resets autostop without
    counting toward ``every_n_messages`` (``note_activation_changed``, [R15.03]).
    Only a real transition carries a notice, which is what bounds the reset.
    """
    try:
        await Publisher(room_channel(notice.chatroom_id)).emit(
            "message.created",
            {
                "message_id": str(notice.message_id),
                "sender_type": "system",
                "sender_id": None,
                "created_at": notice.created_at.isoformat() if notice.created_at else None,
            },
        )
    except Exception:
        _log.error("realtime publish failed for activation notice %s", notice.message_id, exc_info=True)
    from contexts.conversation.interfaces.facade import ConversationFacade
    from shared_kernel.db.session import async_session

    try:
        async with async_session() as db:
            await ConversationFacade(db).note_activation_changed(chatroom_id=notice.chatroom_id)
    except Exception:
        _log.warning("wake-up update failed for activation notice %s", notice.message_id, exc_info=True)


async def dispatch_activation_started(
    activation: ActivityActivation,
    activity_type: ActivityType | None,
    *,
    initiating_agent: InitiatingAgent | None = None,
    notice: ActivationNotice | None = None,
) -> None:
    """Tell one room a round began.

    This channel is a blind relay to every participant, chatroom guests included,
    so ``initiating_agent`` is the disclosure decision and the caller owns it — see
    :class:`InitiatingAgent`. ``None`` covers both "a human started this" and "an
    agent did, and must not be named here"; the payload then carries neither field,
    so the two are indistinguishable on the wire, which is the point.

    The agent is resolved by the caller because this context cannot import the
    agents context ([R30.05]).
    """
    try:
        payload: dict[str, Any] = {
            "activation_id": str(activation.id),
            "activity_type_id": str(activation.activity_type_id),
            "started_by": str(activation.started_by_user_id),
            # Live starts are most of an autonomous class's rounds; without this the
            # countdown would wait for the next full read ([R30.46]).
            "time_limit_minutes": activation.time_limit_minutes,
            "deadline_at": activation.deadline_at.isoformat() if activation.deadline_at else None,
            "brief": activation.brief,
        }
        if initiating_agent is not None:
            payload["started_by_agent_id"] = str(initiating_agent.agent_id)
            if initiating_agent.name is not None:
                payload["started_by_agent_name"] = initiating_agent.name
        if activity_type is not None:
            # Same participant projection as the HTTP reads (R30.26) — no
            # validator_config on any realtime payload.
            payload["activity_type"] = activity_type_public_payload(activity_type)
        await Publisher(room_channel(activation.chatroom_id)).emit("activity.activation.started", payload)
    except Exception:
        _log.error("realtime publish failed for activity activation %s", activation.id, exc_info=True)
    if notice is not None:
        await dispatch_activation_notice(notice)
    await dispatch_dashboard_activation_changed(activation.chatroom_id)


async def dispatch_activation_ended(
    chatroom_id: uuid.UUID,
    activation_id: uuid.UUID,
    *,
    notice: ActivationNotice | None = None,
) -> None:
    """Tell one room its activation ended. Public because several routes across two
    modules, plus the agent runtime's ``end_activity`` tool, end activations — and
    each must broadcast the same event after its own commit."""
    try:
        await Publisher(room_channel(chatroom_id)).emit(
            "activity.activation.ended", {"activation_id": str(activation_id)}
        )
    except Exception:
        _log.error("realtime publish failed for ended activity activation %s", activation_id, exc_info=True)
    if notice is not None:
        await dispatch_activation_notice(notice)
    await dispatch_dashboard_activation_changed(chatroom_id)


async def dispatch_activation_progress(facade: ActivitiesFacade, activation: ActivityActivation) -> None:
    """Tell the facilitator who started this round that its progress moved.

    Addressed to that one user's channel, never the room's ([R28.13] does the
    same for observations): the counts are the facilitator's view of the class,
    and in a two-person group "1 finished" identifies the other participant.

    A delegated round reaches the same recipient, because ``started_by_user_id``
    stays the granting teacher whoever pressed start ([R30.37]) — that property is
    load-bearing for this function and must not be traded away.

    Post-commit and best-effort in both halves -- the count read as much as the
    publish. The write is already durable, so neither a stale count nor a Redis
    hiccup may surface as a failed request.

    A dropped event does NOT self-heal for the starter: they are the only viewer
    this targets and they have no poll (``useActivationProgress`` polls only the
    viewers who cannot receive it), so they hold a stale count until the next
    event or a remount. That is the accepted cost of keeping per-round counts off
    the room channel -- and the reason every writer that moves the counts has to
    call this, the submit path included.
    """
    try:
        completed, in_progress = await facade.count_activation_sessions(
            chatroom_id=activation.chatroom_id, activation_id=activation.id
        )
        await Publisher(user_channel(activation.started_by_user_id)).emit(
            "activity.session.completion",
            {
                "chatroom_id": str(activation.chatroom_id),
                "activation_id": str(activation.id),
                "completed": completed,
                "in_progress": in_progress,
            },
        )
    except Exception:
        _log.warning("activity progress publish failed for activation %s", activation.id, exc_info=True)


async def dispatch_room_activation_progress(facade: ActivitiesFacade, chatroom_id: uuid.UUID) -> None:
    """As :func:`dispatch_activation_progress`, for a caller holding the room
    rather than the round.

    The submit path is the case: it has committed by the time it reaches here, so
    re-reading the active activation is both cheaper and less fragile than
    threading it out through ``submit``'s return. ``None`` means the facilitator
    ended the round in between, which is exactly when there is nothing to report.
    """
    try:
        activation = await facade.get_active_activation(chatroom_id)
    except Exception:
        _log.warning("activity progress lookup failed for room %s", chatroom_id, exc_info=True)
        return
    if activation is None:
        return
    await dispatch_activation_progress(facade, activation)


async def dispatch_group_proposal(event: str, tally: GroupProposalTally) -> None:
    """Tell a room that one of its groups opened, moved, or settled a vote.

    THE PAYLOAD IS IDS AND COUNTS. Never the proposed answer, and never a
    per-person vote ([R30.42], AC-11). This channel is a blind relay to every
    participant and to every agent reading the room, so anything on it is
    effectively public to the class: the room learns that a group is deciding,
    and only the group sees what and who.

    ``required`` and the three counts are here because they are what a
    participant's card renders, and withholding them would force the client to
    refetch on every event -- which is more disclosure, not less, since the
    refetch returns strictly more.

    Post-commit and best-effort, like every other dispatch in this module.
    """
    proposal = tally.proposal
    try:
        await Publisher(room_channel(proposal.chatroom_id)).emit(
            event,
            {
                "proposal_id": str(proposal.id),
                "activation_id": str(proposal.activation_id),
                "activity_type_id": str(proposal.activity_type_id),
                "member_group_id": str(proposal.member_group_id),
                "status": proposal.status.value,
                "required_approvals": proposal.required_approvals,
                "approvals": tally.approvals,
                "rejections": tally.rejections,
                "undecided": tally.undecided,
                "voter_count": len(proposal.voter_user_ids),
            },
        )
    except Exception:
        _log.error("realtime publish failed for group proposal %s", proposal.id, exc_info=True)


async def dispatch_game_updated(chatroom_id: uuid.UUID, activation_id: uuid.UUID, version: int) -> None:
    """Tell a room that its game moved, so every client refetches.

    THE PAYLOAD IS TWO IDS AND A VERSION, and must stay that way. The room channel
    has no per-recipient filtering, so a rack, a pile or a drawn tile on it would
    reach every seat and every agent reading the room. A client that sees a version
    newer than its own refetches, and the refetch is where the per-viewer view is
    built.

    Post-commit and best-effort, like every other dispatch in this module.
    """
    try:
        await Publisher(room_channel(chatroom_id)).emit(
            "activity.game.updated",
            {"activation_id": str(activation_id), "version": version},
        )
    except Exception:
        _log.error("realtime publish failed for game of activation %s", activation_id, exc_info=True)


async def dispatch_game_staged(chatroom_id: uuid.UUID, activation_id: uuid.UUID, version: int) -> None:
    """Tell a room that the player on turn changed what they are arranging.

    Ids and the version only, for the reason :func:`dispatch_game_updated` gives: the
    arrangement itself is read back through the game read, which fills in faces.
    """
    try:
        await Publisher(room_channel(chatroom_id)).emit(
            "activity.game.staged",
            {"activation_id": str(activation_id), "version": version},
        )
    except Exception:
        _log.error("realtime publish failed for staging of activation %s", activation_id, exc_info=True)


async def dispatch_group_proposal_expired(
    chatroom_id: uuid.UUID, proposal_id: uuid.UUID, member_group_id: uuid.UUID
) -> None:
    """The worker sweep's counterpart to :func:`dispatch_group_proposal`.

    A separate function because the sweep holds no tally: it expired the row
    without counting votes, and reading them back to fill a payload the client
    only uses to stop showing a card would be work for nothing.
    """
    try:
        await Publisher(room_channel(chatroom_id)).emit(
            "activity.proposal.resolved",
            {
                "proposal_id": str(proposal_id),
                "member_group_id": str(member_group_id),
                "status": ProposalStatus.EXPIRED.value,
            },
        )
    except Exception:
        _log.error("realtime publish failed for expired proposal %s", proposal_id, exc_info=True)


async def _resolve_project_id(chatroom_id: uuid.UUID) -> uuid.UUID | None:
    """Best-effort project_id lookup for the project channel ([R33.03])."""
    from shared_kernel.db.session import async_session

    try:
        async with async_session() as db:
            from contexts.conversation.interfaces.facade import ConversationFacade

            return await ConversationFacade(db).project_id_for_chatroom(chatroom_id)
    except Exception:
        _log.warning("project_id lookup failed for chatroom %s", chatroom_id, exc_info=True)
        return None


async def dispatch_dashboard_activation_changed(chatroom_id: uuid.UUID) -> None:
    """Invalidate project dashboards without exposing room-specific activity ([R33.03])."""
    pid = await _resolve_project_id(chatroom_id)
    if pid is None:
        return
    try:
        await Publisher(project_channel(pid)).emit(
            "dashboard.invalidated",
            {},
        )
    except Exception:
        _log.warning("dashboard activation emit failed for room %s", chatroom_id, exc_info=True)


async def dispatch_dashboard_submission_validated(
    chatroom_id: uuid.UUID,
) -> None:
    """Invalidate project dashboards without exposing room-specific activity ([R33.03])."""
    pid = await _resolve_project_id(chatroom_id)
    if pid is None:
        return
    try:
        await Publisher(project_channel(pid)).emit(
            "dashboard.invalidated",
            {},
        )
    except Exception:
        _log.warning("dashboard submission emit failed for room %s", chatroom_id, exc_info=True)


__all__ = [
    "InitiatingAgent",
    "activity_type_public_payload",
    "dispatch_activation_ended",
    "dispatch_activation_notice",
    "dispatch_activation_progress",
    "dispatch_activation_started",
    "dispatch_dashboard_activation_changed",
    "dispatch_dashboard_submission_validated",
    "dispatch_game_updated",
    "dispatch_group_proposal",
    "dispatch_group_proposal_expired",
    "dispatch_room_activation_progress",
]
