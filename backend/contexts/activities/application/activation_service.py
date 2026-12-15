"""Facilitator-controlled room-level activity activation lifecycle."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from contexts.activities.application.activation_notice import (
    EVENT_ENDED,
    EVENT_STARTED,
    ConversationActivationNotices,
)
from contexts.activities.application.policy_service import ActivityPolicyService
from contexts.activities.application.ports import (
    ActivationNoticeWriter,
    ActivityActivationRepository,
    ActivitySessionCloser,
    ActivityTypeOptInReader,
    ActivityTypeReader,
    GameLifecycle,
    GroupProposalExpirer,
)
from contexts.activities.application.reachability import resolve_reachable_type
from contexts.activities.domain.errors import (
    ActivityActivationNotFound,
    ActivityAlreadyActive,
)
from contexts.activities.domain.models import (
    ActivityActivation,
    ActivityActivationEndResult,
    ActivityActivationStartResult,
    ActivityType,
)
from contexts.activities.domain.round_brief import normalize_round_brief
from contexts.activities.infrastructure.repositories.optin_repo import (
    ProjectActivityTypeOptInRepository,
)
from contexts.activities.infrastructure.repositories.proposal_repo import GroupProposalRepository
from contexts.activities.infrastructure.repositories.session_repo import ActivitySessionRepository
from contexts.activities.infrastructure.repositories.time_limit_repo import RoomTimeLimitRepository
from shared_kernel import audit

# What tells a delegated activation event apart from a facilitator's in the audit
# trail ([R30.37]). `via` is spelled out rather than left implicit in the presence
# of an agent id, so one stable key filters both actions.
_VIA_AGENT_TOOL = "agent_tool"


def _delegation_metadata(key: str, agent_id: uuid.UUID | None) -> dict[str, str]:
    """The two audit keys a delegated activation carries, or nothing at all.

    ``key`` differs per action on purpose. An agent holding the grant may end a
    round a *teacher* started, so recording that agent under `started_by_agent_id`
    on the ended event would assert something false about who started it; the ended
    event says `ended_by_agent_id` instead. Emitting nothing at all on the
    facilitator path keeps the historical rows honest — they were written by code
    that made no claim either way.
    """
    if agent_id is None:
        return {}
    return {key: str(agent_id), "via": _VIA_AGENT_TOOL}


@dataclass(frozen=True, slots=True)
class _RoundStart:
    """What creating one round needs, gathered so the start can run inside a savepoint."""

    chatroom_id: uuid.UUID
    activity_type: ActivityType
    started_by_user_id: uuid.UUID
    started_by_agent_id: uuid.UUID | None
    brief: str | None
    actor_ip: str | None
    request_id: uuid.UUID | None


class ActivationService:
    def __init__(
        self,
        db: AsyncSession,
        *,
        activation_repo: ActivityActivationRepository,
        type_repo: ActivityTypeReader,
        optin_repo: ActivityTypeOptInReader | None = None,
        session_repo: ActivitySessionCloser | None = None,
        proposal_repo: GroupProposalExpirer | None = None,
        notices: ActivationNoticeWriter | None = None,
        time_limits: RoomTimeLimitRepository | None = None,
        games: GameLifecycle | None = None,
    ) -> None:
        self._db = db
        # Built on first use: only a game type ever needs it, and constructing the
        # game service reads settings.
        self._games = games
        self._repo = activation_repo
        self._type_repo = type_repo
        # Defaulted from the session so the facade's construction stays a one-liner
        # and a test double supplying only the two repos it exercises keeps working;
        # the opt-in table is read only for platform-scoped types.
        self._optin_repo = optin_repo or ProjectActivityTypeOptInRepository(db)
        # Ending a round closes the sessions answered under it, so this service
        # owns a session writer -- narrowed to that one method (see the port), and
        # defaulted for the same reason as the opt-in reader above.
        self._session_repo: ActivitySessionCloser = session_repo or ActivitySessionRepository(db)
        # Ending a round also resolves every proposal still open under it (AC-9),
        # for the same reason it closes the sessions: a vote that outlives its
        # round would otherwise produce a submission after the class moved on.
        self._proposal_repo: GroupProposalExpirer = proposal_repo or GroupProposalRepository(db)
        self._notices: ActivationNoticeWriter = notices or ConversationActivationNotices(db)
        self._policy = ActivityPolicyService(db)
        self._time_limits = time_limits or RoomTimeLimitRepository(db)

    def _game_lifecycle(self) -> GameLifecycle:
        if self._games is None:
            from contexts.activities.application.game_service import GameService

            self._games = GameService(self._db)
        return self._games

    async def start(
        self,
        *,
        project_id: uuid.UUID,
        chatroom_id: uuid.UUID,
        activity_type_id: uuid.UUID,
        started_by_user_id: uuid.UUID,
        actor_ip: str | None,
        request_id: uuid.UUID | None = None,
        started_by_agent_id: uuid.UUID | None = None,
        brief: str | None = None,
    ) -> ActivityActivationStartResult:
        """Start a round. ``started_by_agent_id`` marks a delegated start ([R30.37]).

        The delegated path differs only in what is *recorded*: both gates below run
        identically for it, in the same order, on this same method — there is no
        second code path an agent could take. ``started_by_user_id`` is the granting
        teacher either way. ``brief`` is normalised here for both paths, before any
        gate, so a refused brief produces nothing.
        """
        normalized_brief = normalize_round_brief(brief)
        # Tenant isolation ([R30.09], [R30.33]): the caller supplies the type id,
        # so this is the gate — not the picker the facilitator chose it from.
        activity_type = await resolve_reachable_type(
            type_reader=self._type_repo,
            optin_reader=self._optin_repo,
            activity_type_id=activity_type_id,
            project_id=project_id,
        )

        # [R30.30] second gate, and the one that gives a tightened policy any
        # reach over the installed base: the type is checked as *stored*, so a
        # policy change applies without the platform rewriting anyone's row.
        # Ordered before create_active so a violating type never produces an
        # activation, an audit event, or a room broadcast.
        await self._policy.assert_type_allowed(activity_type)

        round_args = _RoundStart(
            chatroom_id=chatroom_id,
            activity_type=activity_type,
            started_by_user_id=started_by_user_id,
            started_by_agent_id=started_by_agent_id,
            brief=normalized_brief,
            actor_ip=actor_ip,
            request_id=request_id,
        )
        if activity_type.is_game:
            # A game that cannot be dealt (no lexicon, too few people connected) must
            # leave no activation behind. The route rolls the request back on the
            # error, but a delegated start is a tool that reports the error to the
            # model and lets the turn commit, so the attempt is undone here, at the
            # one place every caller passes through.
            async with self._db.begin_nested():
                return await self._start_round(round_args)
        return await self._start_round(round_args)

    async def _start_round(self, args: _RoundStart) -> ActivityActivationStartResult:
        chatroom_id = args.chatroom_id
        activity_type = args.activity_type
        activity_type_id = activity_type.id
        started_by_user_id = args.started_by_user_id
        started_by_agent_id = args.started_by_agent_id
        normalized_brief = args.brief
        actor_ip = args.actor_ip
        request_id = args.request_id
        activation_id = await self._repo.create_active(
            chatroom_id=chatroom_id,
            activity_type_id=activity_type_id,
            started_by_user_id=started_by_user_id,
            started_by_agent_id=started_by_agent_id,
            time_limit_minutes=await self.resolve_time_limit(chatroom_id, activity_type),
            brief=normalized_brief,
        )
        if activation_id is None:
            active = await self._repo.get_active(chatroom_id)
            if active is None:  # pragma: no cover - a partial-unique conflict has a winner
                raise ActivityActivationNotFound(str(chatroom_id))
            if active.activity_type_id != activity_type_id:
                raise ActivityAlreadyActive(str(active.id))
            # [R30.45]: nothing began, so no notice; the brief is immutable ([R30.21]).
            return ActivityActivationStartResult(activation=active, already_running=True)

        activation = await self._repo.get(activation_id)
        if activation is None:  # pragma: no cover - inserted in this transaction
            raise ActivityActivationNotFound(str(activation_id))
        await audit.emit(
            self._db,
            audit.AuditEvent(
                action="activity.activation_started",
                actor_user_id=started_by_user_id,
                actor_ip=actor_ip,
                resource_type="activity_activation",
                resource_id=activation.id,
                metadata={
                    "chatroom_id": str(chatroom_id),
                    "activity_type_id": str(activity_type_id),
                    # Absent, not null, on a human-started round: the two keys are
                    # what makes a delegated round distinguishable in the trail
                    # (AC-12), and a `via: "facilitator"` on every historical row
                    # would be a claim this code never made about them.
                    **_delegation_metadata("started_by_agent_id", started_by_agent_id),
                    # Presence and length only: the text is class-visible, but the
                    # audit trail records facts about the action, not its content.
                    **({"brief_chars": str(len(normalized_brief))} if normalized_brief else {}),
                },
                request_id=request_id,
            ),
        )
        if activity_type.is_game:
            # In this transaction, so a game that cannot be dealt (no lexicon, too
            # few people connected) leaves no activation behind either.
            await self._game_lifecycle().start_for_activation(
                activation=activation, activity_type=activity_type
            )
        notice = await self._notices.write(
            chatroom_id=chatroom_id,
            activation_id=activation.id,
            activity_type=activity_type,
            event=EVENT_STARTED,
        )
        return ActivityActivationStartResult(activation=activation, notice=notice)

    async def end(
        self,
        *,
        chatroom_id: uuid.UUID,
        activation_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        actor_ip: str | None,
        request_id: uuid.UUID | None = None,
        ended_by_agent_id: uuid.UUID | None = None,
    ) -> ActivityActivationEndResult:
        """End a round. ``ended_by_agent_id`` marks a delegated end ([R30.37]).

        Recorded on the audit event only — the ended activation keeps
        ``started_by_agent_id`` as the record of who *started* it, which is a
        different fact and must not be overwritten by whoever ended it.
        """
        activation = await self._repo.get(activation_id)
        if activation is None or activation.chatroom_id != chatroom_id:
            raise ActivityActivationNotFound(str(activation_id))
        if await self._repo.end(activation_id):
            # The round is over, so nothing answered under it stays open ([R30.22]).
            # Every path that ends an activation -- the facilitator's route, a type
            # delete, an admin platform-type delete, a project opt-out -- goes
            # through here, which is what makes this one call the whole cascade.
            # Ordered before the audit so the count is a fact about what happened,
            # not a prediction.
            sessions_closed = await self._session_repo.close_open_for_activation(activation_id)
            # AC-9. In the same transaction as the end, so there is no window in
            # which the round is over and a proposal can still be accepted.
            proposals_expired = await self._proposal_repo.expire_open_for_activation(activation_id)
            # The type may already be soft-deleted by a cascade's caller; the notice
            # then names no activity rather than failing the end.
            ended_type = await self._type_repo.get(activation.activity_type_id)
            # A type gone from under the round cannot say whether it was a game, so
            # the lookup by activation decides; it is a no-op when there is no game.
            if ended_type is None or ended_type.is_game:
                await self._game_lifecycle().finish_for_activation(activation_id)
            await audit.emit(
                self._db,
                audit.AuditEvent(
                    action="activity.activation_ended",
                    actor_user_id=actor_user_id,
                    actor_ip=actor_ip,
                    resource_type="activity_activation",
                    resource_id=activation_id,
                    metadata={
                        "chatroom_id": str(chatroom_id),
                        "activity_type_id": str(activation.activity_type_id),
                        "sessions_closed": str(sessions_closed),
                        "proposals_expired": str(len(proposals_expired)),
                        **_delegation_metadata("ended_by_agent_id", ended_by_agent_id),
                    },
                    request_id=request_id,
                ),
            )
            # Written on every end path, since every one comes through here.
            notice = await self._notices.write(
                chatroom_id=chatroom_id,
                activation_id=activation_id,
                activity_type=ended_type,
                event=EVENT_ENDED,
            )
            updated = await self._repo.get(activation_id)
            return ActivityActivationEndResult(
                activation=updated or activation, transitioned=True, notice=notice
            )
        return ActivityActivationEndResult(activation=activation, transitioned=False)

    async def get_active(self, chatroom_id: uuid.UUID) -> ActivityActivation | None:
        return await self._repo.get_active(chatroom_id)

    async def resolve_time_limit(self, chatroom_id: uuid.UUID, activity_type: ActivityType) -> int | None:
        """The room's override for this type, else the type default, else none ([R30.46]).

        A stored override of ``None`` means the room chose no limit, which is why
        the presence of the key, not its value, decides whether the default applies.
        """
        overrides = await self._time_limits.for_room(chatroom_id)
        if activity_type.id in overrides:
            return overrides[activity_type.id]
        return activity_type.default_time_limit_minutes


__all__ = ["ActivationService"]
