"""Activities facade — the public surface for routes, the validation worker, and
the observer context provider.

Thin pass-throughs to the application services (caller owns commit). This is the
ONLY way other layers touch the activities context; the context itself imports
only the conversation facade + shared_kernel (never the agents context).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from contexts.activities.application.activation_service import ActivationService
from contexts.activities.application.aggregation_service import _WATCHLIST_IDLE_MINUTES, AggregationService
from contexts.activities.application.example_service import (
    ActivityExampleService,
    CatalogueEntry,
    InstallReport,
    PlatformExample,
)
from contexts.activities.application.game_service import GameService, PlayResult, StagingPublished
from contexts.activities.application.game_view import (
    GameRead,
    GameView,
    MoveView,
    SeatView,
    SetView,
    StagingView,
    SummaryView,
    TileView,
)
from contexts.activities.application.group_proposal_service import GroupProposalService
from contexts.activities.application.observation_aggregates import ObservationAggregateService
from contexts.activities.application.platform_events import PlatformActivityEvents
from contexts.activities.application.policy_service import ActivityPolicyService
from contexts.activities.application.reachability import resolve_reachable_type
from contexts.activities.application.session_service import ActivitySessionService
from contexts.activities.application.submission_service import SubmissionService
from contexts.activities.application.type_service import ActivityTypeService, TypeRegistration
from contexts.activities.application.validators.registry import ValidatorInfo, list_registered
from contexts.activities.domain.creativity_judge import JudgeStatus
from contexts.activities.domain.errors import (
    ActivityTypeNotFound,
    ActivityTypeViolatesPolicy,
    PlatformActivityTypeReadOnly,
)
from contexts.activities.domain.game import GameStatus, Structure
from contexts.activities.domain.group_consent import is_individual_type
from contexts.activities.domain.models import (
    TIME_LIMIT_MINUTES_RANGE,
    ActivationNotice,
    ActivationStatus,
    ActivityActivation,
    ActivityActivationEndResult,
    ActivityActivationStartResult,
    ActivityAggregate,
    ActivityPolicy,
    ActivitySession,
    ActivitySessionCompletionResult,
    ActivitySubmission,
    ActivityType,
    ActivityTypeScope,
    AttemptSummary,
    EndedActivation,
    FieldCoverage,
    GameTurnDue,
    GroupKind,
    GroupProposalResolution,
    GroupProposalTally,
    GroupRoundView,
    GroupSubmissionState,
    Keep,
    MandalaGrid,
    MemberGroupRef,
    PlatformActivityEvent,
    PolicyImpact,
    ProposalStateRow,
    ProposalStatus,
    RecentActivityRow,
    ResearchExportGame,
    ResearchExportSubmission,
    RoomActivityState,
    RoomGameState,
    RoundDashboardAggregate,
    RoundSubject,
    RoundSubjectCount,
    SubjectCreativity,
    SubjectKind,
    SubmissionForJudging,
    TimeseriesBucket,
    ValidationResult,
    ValidatorKind,
    WatchlistEntry,
)
from contexts.activities.infrastructure.repositories.activation_repo import ActivationRepository
from contexts.activities.infrastructure.repositories.game_repo import GameRepository
from contexts.activities.infrastructure.repositories.optin_repo import (
    ProjectActivityTypeOptInRepository,
)
from contexts.activities.infrastructure.repositories.proposal_repo import GroupProposalRepository
from contexts.activities.infrastructure.repositories.session_repo import ActivitySessionRepository
from contexts.activities.infrastructure.repositories.submission_repo import ActivitySubmissionRepository
from contexts.activities.infrastructure.repositories.time_limit_repo import RoomTimeLimitRepository
from contexts.activities.infrastructure.repositories.type_repo import ActivityTypeRepository
from shared_kernel import audit
from shared_kernel.auth.clients import now

# Upper bound on the admin form's "how many types would this break" preview. A
# platform with more live types than this gets an undercount, which the API
# reports as approximate rather than silently truncating.
_POLICY_PREVIEW_SCAN = 500


def _trailing(moves: Sequence[MoveView], holds: Callable[[MoveView], bool]) -> int:
    """How many of the newest moves in a row satisfy ``holds``; ``moves`` is oldest first."""
    count = 0
    for move in reversed(moves):
        if not holds(move):
            break
        count += 1
    return count


def _structures(raw: Sequence[str | None] | None) -> tuple[Structure | None, ...] | None:
    """The route's structure names as the domain's; the route has already validated them."""
    if raw is None:
        return None
    return tuple(Structure(value) if value is not None else None for value in raw)


__all__ = [
    "TIME_LIMIT_MINUTES_RANGE",
    "ActivationNotice",
    "ActivationStatus",
    "ActivitiesFacade",
    "ActivityActivation",
    "ActivityActivationEndResult",
    "ActivityActivationStartResult",
    "ActivityAggregate",
    "ActivitySession",
    "ActivitySessionCompletionResult",
    "ActivitySubmission",
    "ActivityType",
    "ActivityTypeScope",
    "AttemptSummary",
    "CatalogueEntry",
    "EndedActivation",
    "FieldCoverage",
    "GameRead",
    "GameTurnDue",
    "GameView",
    "GroupProposalResolution",
    "GroupProposalTally",
    "GroupRoundView",
    "GroupSubmissionState",
    "InstallReport",
    "MandalaGrid",
    "MemberGroupRef",
    "MoveView",
    "PlatformActivityEvent",
    "PlatformExample",
    "PlayResult",
    "ProposalStateRow",
    "RecentActivityRow",
    "RoomActivityState",
    "RoundDashboardAggregate",
    "RoundSubject",
    "RoundSubjectCount",
    "SeatView",
    "SetView",
    "StagingView",
    "Structure",
    "SubjectKind",
    "SummaryView",
    "TileView",
    "TimeseriesBucket",
    "ValidationResult",
    "ValidatorInfo",
    "ValidatorKind",
    "WatchlistEntry",
]


class ActivitiesFacade:
    WATCHLIST_IDLE_MINUTES = _WATCHLIST_IDLE_MINUTES

    def __init__(self, db: AsyncSession) -> None:
        self._db = db
        self._types = ActivityTypeService(db)
        activation_repo = ActivationRepository(db)
        self._activation_repo = activation_repo
        self._session_repo = ActivitySessionRepository(db)
        self._type_repo = ActivityTypeRepository(db)
        self._optin_repo = ProjectActivityTypeOptInRepository(db)
        self._policy = ActivityPolicyService(db)
        self._activation = ActivationService(
            db,
            activation_repo=activation_repo,
            type_repo=self._type_repo,
            optin_repo=self._optin_repo,
        )
        self._sessions = ActivitySessionService(db, activation_repo=activation_repo)
        self._submissions = SubmissionService(db, activation_repo=activation_repo)
        self._proposals = GroupProposalService(db, activation_repo=activation_repo)
        self._aggregation = AggregationService(db)
        self._observation_aggregates = ObservationAggregateService(db)
        self._examples = ActivityExampleService(db)
        self._games_service: GameService | None = None

    @property
    def _games(self) -> GameService:
        # Built on first use: every route builds a facade, and only the game routes
        # need the lexicon provider and the roster reader behind this service.
        if self._games_service is None:
            self._games_service = GameService(self._db)
        return self._games_service

    # -- Types --------------------------------------------------------------

    async def register_type(
        self,
        *,
        project_id: uuid.UUID,
        key: str,
        name: str,
        payload_schema: dict[str, Any],
        validator_kind: ValidatorKind,
        validator_config: dict[str, Any],
        retention_days: int | None,
        expose_payload_to_agent: bool = True,
        echo_includes_content: bool = False,
        group_config: dict[str, Any] | None = None,
        default_time_limit_minutes: int | None = None,
        actor_user_id: uuid.UUID,
        actor_ip: str | None,
        request_id: uuid.UUID | None = None,
        creativity_scoring: dict[str, Any] | None = None,
        game_config: dict[str, Any] | None = None,
    ) -> TypeRegistration:
        """Register a project-scoped type; the result carries any advisory warning
        the act produced, so a caller that ignores it still registers correctly."""
        return await self._types.register(
            project_id=project_id,
            key=key,
            name=name,
            payload_schema=payload_schema,
            validator_kind=validator_kind,
            validator_config=validator_config,
            retention_days=retention_days,
            expose_payload_to_agent=expose_payload_to_agent,
            echo_includes_content=echo_includes_content,
            group_config=group_config,
            default_time_limit_minutes=default_time_limit_minutes,
            actor_user_id=actor_user_id,
            actor_ip=actor_ip,
            request_id=request_id,
            creativity_scoring=creativity_scoring,
            game_config=game_config,
        )

    async def update_type(
        self,
        *,
        project_id: uuid.UUID,
        type_id: uuid.UUID,
        name: str,
        payload_schema: dict[str, Any],
        validator_kind: ValidatorKind,
        validator_config: dict[str, Any],
        retention_days: int | None,
        expose_payload_to_agent: bool = True,
        echo_includes_content: bool = False,
        group_config: dict[str, Any] | None = None,
        default_time_limit_minutes: int | Keep | None = Keep.KEEP,
        actor_user_id: uuid.UUID,
        actor_ip: str | None,
        request_id: uuid.UUID | None = None,
        creativity_scoring: dict[str, Any] | Keep | None = Keep.KEEP,
        game_config: dict[str, Any] | Keep | None = Keep.KEEP,
    ) -> ActivityType:
        return await self._types.update(
            project_id=project_id,
            type_id=type_id,
            name=name,
            payload_schema=payload_schema,
            validator_kind=validator_kind,
            validator_config=validator_config,
            retention_days=retention_days,
            expose_payload_to_agent=expose_payload_to_agent,
            echo_includes_content=echo_includes_content,
            group_config=group_config,
            default_time_limit_minutes=default_time_limit_minutes,
            actor_user_id=actor_user_id,
            actor_ip=actor_ip,
            request_id=request_id,
            creativity_scoring=creativity_scoring,
            game_config=game_config,
        )

    async def update_platform_type(
        self,
        *,
        type_id: uuid.UUID,
        name: str,
        retention_days: int | None,
        expose_payload_to_agent: bool,
        echo_includes_content: bool,
        actor_user_id: uuid.UUID,
        actor_ip: str | None,
        request_id: uuid.UUID | None = None,
    ) -> ActivityType:
        """Admin edit of an installed example's safe + governance fields ([R30.23])."""
        return await self._types.update_platform_type(
            type_id=type_id,
            name=name,
            retention_days=retention_days,
            expose_payload_to_agent=expose_payload_to_agent,
            echo_includes_content=echo_includes_content,
            actor_user_id=actor_user_id,
            actor_ip=actor_ip,
            request_id=request_id,
        )

    async def list_platform_types(self) -> Sequence[ActivityType]:
        """Every installed platform-scoped type ([R30.32])."""
        return await self._types.list_platform_types()

    @staticmethod
    def list_validators() -> list[ValidatorInfo]:
        """The process-global first-party in-process validators (id + title). No DB
        access: the registry is populated at startup (R30.05/R30.24)."""
        return list_registered()

    # -- Governance policy ([R30.29]) ---------------------------------------

    async def get_activity_policy(self) -> ActivityPolicy:
        """The policy in force; permissive when no admin has saved one."""
        return await self._policy.get_effective()

    async def update_activity_policy(
        self,
        *,
        expose_payload_to_agent_default: bool,
        expose_payload_to_agent_locked: bool,
        echo_includes_content_default: bool,
        echo_includes_content_locked: bool,
        retention_days_default: int | None,
        retention_days_max: int | None,
        expected_version: int | None,
        actor_user_id: uuid.UUID,
        actor_ip: str | None,
        request_id: uuid.UUID | None = None,
    ) -> ActivityPolicy:
        return await self._policy.update(
            expose_payload_to_agent_default=expose_payload_to_agent_default,
            expose_payload_to_agent_locked=expose_payload_to_agent_locked,
            echo_includes_content_default=echo_includes_content_default,
            echo_includes_content_locked=echo_includes_content_locked,
            retention_days_default=retention_days_default,
            retention_days_max=retention_days_max,
            expected_version=expected_version,
            actor_user_id=actor_user_id,
            actor_ip=actor_ip,
            request_id=request_id,
        )

    async def preview_policy_impact(self, policy: ActivityPolicy) -> PolicyImpact:
        """What a candidate policy would block: live types, and rooms running now.

        Read-only preview for the admin form: tightening a policy is otherwise a
        blind action whose cost only surfaces when a facilitator cannot start a
        class ([R30.30] risk note in §10 of the dossier).

        Two scans, each bounded — the bound stays inside the context so callers
        cannot drift from it, and `approximate` reports when either was hit.

        Rejects a self-contradictory candidate for the same reason `update` does.
        Reporting "nothing would break" on a policy the writer will refuse reads
        as approval of it.
        """
        ActivityPolicyService.assert_self_consistent(
            retention_days_default=policy.retention_days_default,
            retention_days_max=policy.retention_days_max,
        )

        async def _breaches(at: ActivityType | None) -> bool:
            if at is None:
                return False
            try:
                await self._policy.assert_allows(
                    expose_payload_to_agent=at.expose_payload_to_agent,
                    echo_includes_content=at.echo_includes_content,
                    retention_days=at.retention_days,
                    policy=policy,
                )
            except ActivityTypeViolatesPolicy:
                return True
            return False

        types = await self._type_repo.list_all(limit=_POLICY_PREVIEW_SCAN)
        violating_types = sum([1 for at in types if await _breaches(at)])

        # Counted separately from types, and from each activation's own type
        # rather than from the bounded type scan above, which may have truncated
        # before reaching it. An activity already running is the case an admin
        # most needs to see before saving: the two enforcement gates are
        # authoring and activation start, so a tightening does not end a class
        # that is already under way — it only stops the next one.
        activations = await self._activation_repo.list_all_active(limit=_POLICY_PREVIEW_SCAN)
        running_types = await self._type_repo.get_many([a.activity_type_id for a in activations])
        violating_activations = sum(
            [1 for a in activations if await _breaches(running_types.get(a.activity_type_id))]
        )

        return PolicyImpact(
            violating_types=violating_types,
            violating_activations=violating_activations,
            approximate=len(types) >= _POLICY_PREVIEW_SCAN or len(activations) >= _POLICY_PREVIEW_SCAN,
        )

    async def list_all_types(
        self, *, cursor: uuid.UUID | None = None, limit: int = 50
    ) -> Sequence[ActivityType]:
        """Live types across every project, for the admin governance view ([R30.31]).

        Deliberately tenant-unscoped: the only caller is the admin-gated route. It
        returns domain models, so the caller resolves project names through the
        tenancy facade rather than joining ([R30.09]).
        """
        return await self._type_repo.list_all(cursor=cursor, limit=limit)

    async def list_all_active_activations(
        self, *, cursor: uuid.UUID | None = None, limit: int = 50
    ) -> Sequence[ActivityActivation]:
        """Every ACTIVE activation across every room, for the admin view ([R30.31])."""
        return await self._activation_repo.list_all_active(cursor=cursor, limit=limit)

    async def get_types_by_ids(self, type_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, ActivityType]:
        """Batch-resolve types by id, keyed by id, so an activation listing can name
        its type without a per-row query or a cross-table join."""
        return await self._type_repo.get_many(type_ids)

    async def list_types(self, project_id: uuid.UUID) -> Sequence[ActivityType]:
        """Every type this project may **use**: its own, plus platform types it
        opted into ([R30.33]). Callers asking which types the project *owns* want
        :meth:`list_owned_types` — a platform row is read-only to a Project Owner
        and is not a substitute for an owned copy."""
        return await self._types.list_types(project_id)

    async def list_owned_types(self, project_id: uuid.UUID) -> Sequence[ActivityType]:
        """Every type this project **owns**. The complement of :meth:`list_types`'
        second population; see that method for why the two are not interchangeable."""
        return await self._types.list_owned_types(project_id)

    async def get_type(self, type_id: uuid.UUID) -> ActivityType | None:
        """An unscoped read by id. Callers holding a project context must use
        :meth:`resolve_type_for_project` instead — this one answers "does the row
        exist", not "may this project see it"."""
        return await self._types.get_type(type_id)

    async def resolve_type_for_project(
        self, *, project_id: uuid.UUID, activity_type_id: uuid.UUID
    ) -> ActivityType:
        """The type a project may use, or ``ActivityTypeNotFound`` ([R30.33]).

        The route-facing face of ``application.reachability``: room-scoped reads
        take a type id from the client just as the write paths do, so they need the
        same gate rather than a ``project_id`` comparison that a platform row (with
        no project) can never satisfy.
        """
        return await resolve_reachable_type(
            type_reader=self._type_repo,
            optin_reader=self._optin_repo,
            activity_type_id=activity_type_id,
            project_id=project_id,
        )

    # -- Shipped examples ([R30.32], [R30.33]) ------------------------------

    async def list_example_catalogue(self) -> tuple[CatalogueEntry, ...]:
        """Every shipped course with its install state (admin surface)."""
        return await self._examples.list_catalogue()

    async def install_example_course(
        self,
        *,
        course_key: str,
        actor_user_id: uuid.UUID,
        actor_ip: str | None,
        request_id: uuid.UUID | None = None,
    ) -> InstallReport:
        return await self._examples.install_course(
            course_key=course_key,
            actor_user_id=actor_user_id,
            actor_ip=actor_ip,
            request_id=request_id,
        )

    async def list_platform_examples_for_project(self, project_id: uuid.UUID) -> tuple[PlatformExample, ...]:
        """Installed platform types plus this project's enabled state."""
        return await self._examples.list_for_project(project_id)

    async def opt_project_in(
        self,
        *,
        project_id: uuid.UUID,
        activity_type_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        actor_ip: str | None,
        request_id: uuid.UUID | None = None,
    ) -> bool:
        """Enable a platform example; returns whether the project already owns a
        live type under the same key ([R30.02])."""
        return await self._examples.opt_in(
            project_id=project_id,
            activity_type_id=activity_type_id,
            actor_user_id=actor_user_id,
            actor_ip=actor_ip,
            request_id=request_id,
        )

    async def opt_project_out(
        self,
        *,
        project_id: uuid.UUID,
        activity_type_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        actor_ip: str | None,
        request_id: uuid.UUID | None = None,
    ) -> list[EndedActivation]:
        """Revoke access, ending only this project's activations ([R30.33])."""
        return await self._examples.opt_out(
            project_id=project_id,
            activity_type_id=activity_type_id,
            actor_user_id=actor_user_id,
            actor_ip=actor_ip,
            request_id=request_id,
        )

    # -- Activations --------------------------------------------------------

    async def start_activation(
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
        """Start a round; ``started_by_agent_id`` marks a delegated start ([R30.37]).

        The delegated caller is the agent runtime's ``start_activity`` tool, and it
        reaches the same service method the HTTP route does — so type reachability
        and the governance policy are enforced once, for both. The result's
        ``notice`` is the room message to publish after commit ([R30.45]).
        """
        return await self._activation.start(
            project_id=project_id,
            chatroom_id=chatroom_id,
            activity_type_id=activity_type_id,
            started_by_user_id=started_by_user_id,
            actor_ip=actor_ip,
            request_id=request_id,
            started_by_agent_id=started_by_agent_id,
            brief=brief,
        )

    async def end_activation(
        self,
        *,
        chatroom_id: uuid.UUID,
        activation_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        actor_ip: str | None,
        request_id: uuid.UUID | None = None,
        ended_by_agent_id: uuid.UUID | None = None,
    ) -> ActivityActivationEndResult:
        return await self._activation.end(
            chatroom_id=chatroom_id,
            activation_id=activation_id,
            actor_user_id=actor_user_id,
            actor_ip=actor_ip,
            request_id=request_id,
            ended_by_agent_id=ended_by_agent_id,
        )

    async def get_active_activation(self, chatroom_id: uuid.UUID) -> ActivityActivation | None:
        return await self._activation.get_active(chatroom_id)

    async def room_activity_state(self, chatroom_id: uuid.UUID) -> RoomActivityState:
        """The room's activity state for its agents ([R30.44]).

        The running activation, else the most recently ended one, with the
        proposal counts and submitting groups of that activation. Raises on a
        failed read: the caller must say "unavailable", never "not started".
        """
        observed_at = now()
        current = (await self._activation_repo.current_for_rooms([chatroom_id])).get(chatroom_id)
        if current is None:
            seated = await PlatformActivityEvents(self._db).game_player_agents(chatroom_id)
            return RoomActivityState(activation=None, observed_at=observed_at, seated_agents=seated)
        activity_type = await self._type_repo.get(current.activity_type_id)
        if current.status is not ActivationStatus.ACTIVE:
            # An ended activation's proposals and submissions are not rendered.
            seated = await PlatformActivityEvents(self._db).game_player_agents(chatroom_id)
            return RoomActivityState(
                activation=current, activity_type=activity_type, observed_at=observed_at, seated_agents=seated
            )
        proposals = await GroupProposalRepository(self._db).state_for_activation(
            chatroom_id=chatroom_id, activation_id=current.id
        )
        submitted = await ActivitySubmissionRepository(self._db).submitted_groups(activation_id=current.id)
        progress = None
        room_group = False
        if is_individual_type(activity_type):
            progress = await PlatformActivityEvents(self._db).connected_progress(chatroom_id, current)
        elif activity_type is None or not activity_type.is_game:
            # A game type is neither individual nor group ([R30.50]), so it has no
            # room-group question to answer either.
            from contexts.conversation.interfaces.facade import ConversationFacade

            project_id = await ConversationFacade(self._db).project_id_for_chatroom(chatroom_id)
            room_group = project_id is not None and await self._proposals.room_group_applies(
                project_id=project_id, chatroom_id=chatroom_id
            )
        game = None
        if activity_type is not None and activity_type.is_game:
            game = await self._room_game_state(chatroom_id)
        return RoomActivityState(
            room_group=room_group,
            activation=current,
            activity_type=activity_type,
            game=game,
            open_proposals=tuple(p for p in proposals if p.status is ProposalStatus.OPEN),
            settled_proposals=tuple(p for p in proposals if p.status is not ProposalStatus.OPEN),
            submitted_groups=tuple(submitted),
            observed_at=observed_at,
            connected_progress=progress,
        )

    async def _room_game_state(self, chatroom_id: uuid.UUID) -> RoomGameState | None:
        view = await self._games.peek(chatroom_id=chatroom_id)
        if view is None:
            return None
        return RoomGameState(
            status=view.status.value,
            end_reason=view.end_reason.value if view.end_reason else None,
            turn=view.turn,
            to_move=view.seats[view.seat].subject_id if view.status is GameStatus.ACTIVE else None,
            turn_deadline=view.turn_deadline,
            pile_count=view.pile_count,
            dismantles_used=view.dismantles_used,
            max_dismantles=view.rules["max_dismantles"],
            max_dismantles_per_turn=view.rules["max_dismantles_per_turn"],
            unit=view.rules["unit"],
            min_set_size=view.rules["min_set_size"],
            racks=tuple((s.subject_id, s.rack_count) for s in view.seats),
            table=tuple(tuple(t.value for t in tiles) for tiles in view.table),
            turns_without_play=_trailing(view.recent_moves, lambda m: m.kind != "play"),
            clock_outs_in_a_row=_trailing(view.recent_moves, lambda m: m.automatic),
            placement=bool(view.rules.get("placement")),
            table_structures=tuple(st.value if st else None for st in view.table_structures),
            table_tiles=tuple(tuple((t.id, t.value) for t in tiles) for tiles in view.table),
            hands=tuple(tuple((t.id, t.value) for t in s.tiles or ()) for s in view.seats),
            agent_seats=frozenset(s.subject_id for s in view.seats if s.is_agent),
        )

    # -- Platform wake facts ([R15.28], [R30.46]) ---------------------------

    async def claim_due_deadlines(self, *, limit: int = 100) -> list[PlatformActivityEvent]:
        """Claim and audit every reached deadline; the caller wakes after commit."""
        return await PlatformActivityEvents(self._db).claim_due_deadlines(limit=limit)

    async def claim_all_submitted(
        self, *, chatroom_id: uuid.UUID, activation_id: uuid.UUID
    ) -> PlatformActivityEvent | None:
        """Claim and audit the round's all-submitted fact, if it now holds."""
        return await PlatformActivityEvents(self._db).claim_if_complete(
            chatroom_id=chatroom_id, activation_id=activation_id
        )

    async def submission_window_event(
        self, *, chatroom_id: uuid.UUID, activation_id: uuid.UUID, window_started_at: dt.datetime
    ) -> PlatformActivityEvent | None:
        """The debounced submission wake's event at the end of its window."""
        return await PlatformActivityEvents(self._db).submission_window_event(
            chatroom_id=chatroom_id, activation_id=activation_id, window_started_at=window_started_at
        )

    async def room_time_limits(self, chatroom_id: uuid.UUID) -> dict[uuid.UUID, int | None]:
        """The room's per-type overrides; a ``None`` value means "no limit"."""
        return await RoomTimeLimitRepository(self._db).for_room(chatroom_id)

    async def replace_room_time_limits(
        self,
        chatroom_id: uuid.UUID,
        limits: Mapping[uuid.UUID, int | None],
        *,
        actor_user_id: uuid.UUID,
        actor_ip: str | None,
        request_id: uuid.UUID | None = None,
    ) -> None:
        """Replace the overrides and audit it; caller owns commit, authorization and
        having resolved every type id for the room's project.

        A running round keeps the limit it snapshotted at start ([R30.46]).
        """
        await RoomTimeLimitRepository(self._db).replace(chatroom_id, limits)
        await audit.emit(
            self._db,
            audit.AuditEvent(
                action="chatroom.activity_time_limits_updated",
                actor_user_id=actor_user_id,
                actor_ip=actor_ip,
                resource_type="chatroom",
                resource_id=chatroom_id,
                metadata={"limits": {str(k): v for k, v in limits.items()}},
                request_id=request_id,
            ),
        )

    async def delete_type(
        self,
        *,
        project_id: uuid.UUID,
        type_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        actor_ip: str | None,
        request_id: uuid.UUID | None = None,
    ) -> list[EndedActivation]:
        """Cascade-delete a *project's* type: end every active activation
        referencing it, then soft-delete the type, all on the caller's transaction
        (R30.23).

        Returns the ``(chatroom_id, activation_id)`` pairs actually transitioned so
        the route can emit ``activity.activation.ended`` per room post-commit. The
        ``project_id`` guard makes this tenant-safe: an owner of one project cannot
        delete another project's type via a mismatched path.

        A platform-scoped type is refused with 403 ([R30.23]) — and the refusal is
        what keeps the unbounded cascade below correct. For a project-scoped type
        the id alone bounds the activation set to one project; for a platform type
        it would span every tenant that opted in, which is an admin's act
        (:meth:`delete_platform_type`), not a project owner's.
        """
        existing = await self._types.get_type(type_id)
        if existing is None:
            raise ActivityTypeNotFound(str(type_id))
        if existing.scope is ActivityTypeScope.PLATFORM:
            raise PlatformActivityTypeReadOnly(str(type_id))
        if existing.project_id != project_id:
            raise ActivityTypeNotFound(str(type_id))

        return await self._cascade_delete(
            type_id=type_id, actor_user_id=actor_user_id, actor_ip=actor_ip, request_id=request_id
        )

    async def delete_platform_type(
        self,
        *,
        type_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        actor_ip: str | None,
        request_id: uuid.UUID | None = None,
    ) -> list[EndedActivation]:
        """Admin-only removal of an installed example ([R30.31], [R30.32]).

        The cascade legitimately spans every tenant here: the type is going away
        for everyone, so every active activation ends and every open session
        closes. Opting one project out is a *different* operation with a
        project-bounded cascade (:meth:`opt_out_project`) — they deliberately do
        not share a code path, because sharing one is exactly how a single
        project's revocation would end another project's class.

        Every project's opt-in row is removed explicitly here, not by the FK's
        ``ON DELETE CASCADE``: the type delete is soft, so the cascade never fires
        and the authorization rows would otherwise outlive the type forever. The
        count is recorded on the ``activity_type.deleted`` audit event rather than
        as a per-project opt-out, which no Project Owner performed.

        Re-installing the course mints a *new* type id, so a project that had
        enabled this example must enable it again — nothing restores the opt-ins
        removed here.

        The removal lives on this path and not in :meth:`_cascade_delete`, which
        the project path also uses: a project-scoped type can hold no opt-in row
        by construction, so putting it there would issue a cross-tenant DELETE on
        every project's own type delete.
        """
        existing = await self._types.get_type(type_id)
        if existing is None or existing.scope is not ActivityTypeScope.PLATFORM:
            raise ActivityTypeNotFound(str(type_id))

        revoked = await self._optin_repo.remove_all_for_type(type_id)

        return await self._cascade_delete(
            type_id=type_id,
            actor_user_id=actor_user_id,
            actor_ip=actor_ip,
            request_id=request_id,
            extra_metadata={"optins_removed": str(len(revoked))},
        )

    async def _cascade_delete(
        self,
        *,
        type_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        actor_ip: str | None,
        request_id: uuid.UUID | None,
        extra_metadata: dict[str, str] | None = None,
    ) -> list[EndedActivation]:
        """End every activation and close every open session for a type, then
        tombstone it. Unbounded across rooms — every caller must have established
        that the type is going away platform-wide or project-wide first.

        ``extra_metadata`` rides onto the delete's audit event, so a caller can
        record what its own cascade did beyond the shared part done here."""
        ended: list[EndedActivation] = []
        for activation in await self._activation_repo.list_active_for_type(type_id):
            result = await self._activation.end(
                chatroom_id=activation.chatroom_id,
                activation_id=activation.id,
                actor_user_id=actor_user_id,
                actor_ip=actor_ip,
                request_id=request_id,
            )
            if result.transitioned:
                ended.append(EndedActivation(activation.chatroom_id, activation.id, result.notice))

        # Force-close any in-flight session so none outlives its type (FU-4).
        await self._sessions.close_open_for_type(type_id)

        await self._types.soft_delete(
            type_id=type_id,
            actor_user_id=actor_user_id,
            actor_ip=actor_ip,
            request_id=request_id,
            extra_metadata=extra_metadata,
        )
        return ended

    # -- Sessions -----------------------------------------------------------

    async def claim_game_end(self, chatroom_id: uuid.UUID) -> PlatformActivityEvent | None:
        """Claim and audit the running round's game-end fact, if its game ended by play.

        Read as stored, like :meth:`game_turn_due`: the callers run right after the
        commit that finished the game.
        """
        view = await self._games.peek(chatroom_id=chatroom_id)
        if view is None or view.status is GameStatus.ACTIVE:
            return None
        return await PlatformActivityEvents(self._db).claim_game_end(
            chatroom_id=chatroom_id, activation_id=view.activation_id, reason=view.end_reason
        )

    async def game_turn_due(self, chatroom_id: uuid.UUID) -> GameTurnDue | None:
        """The running game's turn when an agent seat holds it, else ``None`` ([R30.58]).

        Read as stored, without resolving the clock: the callers run right after
        the commit that moved the turn.
        """
        view = await self._games.peek(chatroom_id=chatroom_id)
        if view is None or view.status is not GameStatus.ACTIVE:
            return None
        seat = view.seats[view.seat]
        if not seat.is_agent:
            return None
        return GameTurnDue(
            chatroom_id=chatroom_id,
            activation_id=view.activation_id,
            version=view.version,
            turn=view.turn,
            agent_id=seat.subject_id,
            turn_deadline=view.turn_deadline,
            placement=bool(view.rules.get("placement")),
        )

    async def read_game(self, *, chatroom_id: uuid.UUID, viewer_subject_id: uuid.UUID | None) -> GameRead:
        """The room's game as the viewer may see it; may persist expired turns, so commit."""
        return await self._games.read(chatroom_id=chatroom_id, viewer_subject_id=viewer_subject_id)

    async def play_game(
        self,
        *,
        chatroom_id: uuid.UUID,
        subject_id: uuid.UUID,
        base_version: int,
        table: Sequence[Sequence[int]],
        structures: Sequence[str | None] | None = None,
    ) -> PlayResult:
        """A committed play, or a refused one that already cost the turn: commit either way."""
        return await self._games.play(
            chatroom_id=chatroom_id,
            subject_id=subject_id,
            base_version=base_version,
            table=table,
            structures=_structures(structures),
        )

    async def put_game_staging(
        self,
        *,
        chatroom_id: uuid.UUID,
        subject_id: uuid.UUID,
        base_version: int,
        sets: Sequence[Sequence[int]],
        loose: Sequence[int],
        structures: Sequence[str | None] | None = None,
    ) -> StagingPublished | None:
        """Show the room what the player on turn is arranging; ``None`` when it could not be kept."""
        return await self._games.put_staging(
            chatroom_id=chatroom_id,
            subject_id=subject_id,
            base_version=base_version,
            sets=sets,
            loose=loose,
            structures=_structures(structures),
        )

    async def draw_game(
        self, *, chatroom_id: uuid.UUID, subject_id: uuid.UUID, base_version: int
    ) -> GameView:
        return await self._games.draw(
            chatroom_id=chatroom_id, subject_id=subject_id, base_version=base_version
        )

    async def open_session(
        self,
        *,
        project_id: uuid.UUID,
        activity_type_id: uuid.UUID,
        chatroom_id: uuid.UUID,
        subject_user_id: uuid.UUID,
        caller_user_id: uuid.UUID | None,
    ) -> ActivitySession:
        return await self._sessions.open_session(
            project_id=project_id,
            activity_type_id=activity_type_id,
            chatroom_id=chatroom_id,
            subject_user_id=subject_user_id,
            caller_user_id=caller_user_id,
        )

    async def close_session(
        self,
        *,
        session_id: uuid.UUID,
        chatroom_id: uuid.UUID,
        subject_user_id: uuid.UUID | None,
        actor_user_id: uuid.UUID,
        actor_ip: str | None,
        request_id: uuid.UUID | None = None,
        actor_guest_room_id: uuid.UUID | None = None,
    ) -> None:
        await self._sessions.close_session(
            session_id=session_id,
            chatroom_id=chatroom_id,
            subject_user_id=subject_user_id,
            actor_user_id=actor_user_id,
            actor_ip=actor_ip,
            request_id=request_id,
            actor_guest_room_id=actor_guest_room_id,
        )

    async def get_session(self, session_id: uuid.UUID) -> ActivitySession | None:
        return await self._sessions.get_session(session_id)

    async def set_session_completion(
        self,
        *,
        project_id: uuid.UUID,
        chatroom_id: uuid.UUID,
        activation_id: uuid.UUID,
        subject_user_id: uuid.UUID,
        caller_user_id: uuid.UUID | None,
        completed: bool,
        actor_user_id: uuid.UUID,
        actor_ip: str | None,
        request_id: uuid.UUID | None = None,
        actor_guest_room_id: uuid.UUID | None = None,
    ) -> ActivitySessionCompletionResult:
        """Set or clear a participant's "I am finished" declaration ([R30.22]).
        The result carries the round, so the route can address its post-commit
        broadcast without a second lookup, and whether anything changed, so a
        repeat click does not replay an event claiming the count moved."""
        return await self._sessions.set_completion(
            project_id=project_id,
            chatroom_id=chatroom_id,
            activation_id=activation_id,
            subject_user_id=subject_user_id,
            caller_user_id=caller_user_id,
            completed=completed,
            actor_user_id=actor_user_id,
            actor_ip=actor_ip,
            request_id=request_id,
            actor_guest_room_id=actor_guest_room_id,
        )

    async def purge_user_activity_rows(self, user_id: uuid.UUID) -> tuple[int, int]:
        """Erase a hard-deleted user's sessions and produced submissions,
        ``(sessions, produced)`` -- what the ``users`` cascades did before 0098.
        Caller owns commit and runs this before deleting the ``users`` row.
        Their group proposals and votes go first, as the 0115-dropped cascades
        did: a proposal may point at a submission the session purge removes."""
        await self._proposals.purge_user_rows(user_id)
        return await self._sessions.purge_user_rows(user_id)

    async def get_session_for_round(
        self,
        *,
        project_id: uuid.UUID,
        chatroom_id: uuid.UUID,
        activation_id: uuid.UUID,
        subject_user_id: uuid.UUID,
        caller_user_id: uuid.UUID | None,
    ) -> ActivitySession | None:
        """A subject's session for one round, or ``None`` — the read counterpart
        of :meth:`set_session_completion`, and how a reloading participant learns
        they had already declared themselves finished. Creates nothing."""
        return await self._sessions.get_for_round(
            project_id=project_id,
            chatroom_id=chatroom_id,
            activation_id=activation_id,
            subject_user_id=subject_user_id,
            caller_user_id=caller_user_id,
        )

    async def count_activation_sessions(
        self, *, chatroom_id: uuid.UUID, activation_id: uuid.UUID
    ) -> tuple[int, int]:
        """``(completed, in_progress)`` for one round — the facilitator's progress
        read ([R30.22]). Counts only; the per-subject roster is a separate
        privacy decision the room-creator gate does not by itself authorize."""
        return await self._sessions.count_for_activation(chatroom_id=chatroom_id, activation_id=activation_id)

    # -- Group proposals ([R30.41], [R30.42]) -------------------------------

    async def create_group_proposal(
        self,
        *,
        project_id: uuid.UUID,
        chatroom_id: uuid.UUID,
        member_group_id: uuid.UUID,
        activity_type_id: uuid.UUID,
        proposer_user_id: uuid.UUID,
        payload: dict[str, Any],
        actor_ip: str | None,
        request_id: uuid.UUID | None = None,
        group_kind: GroupKind = GroupKind.MEMBER_GROUP,
        proposer_is_guest: bool = False,
    ) -> GroupProposalResolution:
        """Open a group's proposal for the live round (AC-5).

        Returns a resolution rather than a tally because creating one can also
        settle it: a fraction that rounds down to a single approval is met by the
        proposer's own, and the caller has to dispatch the resulting submission
        exactly as the vote route does.
        """
        return await self._proposals.create(
            project_id=project_id,
            chatroom_id=chatroom_id,
            member_group_id=member_group_id,
            activity_type_id=activity_type_id,
            proposer_user_id=proposer_user_id,
            payload=payload,
            actor_ip=actor_ip,
            request_id=request_id,
            group_kind=group_kind,
            proposer_is_guest=proposer_is_guest,
        )

    async def vote_on_group_proposal(
        self,
        *,
        project_id: uuid.UUID,
        chatroom_id: uuid.UUID,
        proposal_id: uuid.UUID,
        voter_user_id: uuid.UUID,
        approve: bool,
        actor_ip: str | None,
        request_id: uuid.UUID | None = None,
        voter_is_guest: bool = False,
    ) -> GroupProposalResolution:
        """Record one pinned voter's decision; the result says whether it settled
        the vote and, on acceptance, carries the submission and its reactive-rules
        signal so the route can dispatch post-commit exactly as ``submit`` does."""
        return await self._proposals.vote(
            project_id=project_id,
            chatroom_id=chatroom_id,
            proposal_id=proposal_id,
            voter_user_id=voter_user_id,
            approve=approve,
            actor_ip=actor_ip,
            request_id=request_id,
            voter_is_guest=voter_is_guest,
        )

    async def withdraw_group_proposal(
        self,
        *,
        chatroom_id: uuid.UUID,
        proposal_id: uuid.UUID,
        caller_user_id: uuid.UUID,
        actor_ip: str | None,
        request_id: uuid.UUID | None = None,
        caller_is_guest: bool = False,
    ) -> GroupProposalTally:
        return await self._proposals.withdraw(
            chatroom_id=chatroom_id,
            proposal_id=proposal_id,
            caller_user_id=caller_user_id,
            actor_ip=actor_ip,
            request_id=request_id,
            caller_is_guest=caller_is_guest,
        )

    async def list_group_proposals(
        self,
        *,
        project_id: uuid.UUID,
        chatroom_id: uuid.UUID,
        activation_id: uuid.UUID,
        caller_user_id: uuid.UUID,
        caller_is_room_creator: bool,
    ) -> GroupRoundView:
        """One round's group state for this caller: the proposals they may read
        and the groups they may propose for ([R30.41], [R30.42])."""
        return await self._proposals.list_round_for_caller(
            project_id=project_id,
            chatroom_id=chatroom_id,
            activation_id=activation_id,
            caller_user_id=caller_user_id,
            caller_is_room_creator=caller_is_room_creator,
        )

    async def get_group_proposal(
        self,
        *,
        chatroom_id: uuid.UUID,
        proposal_id: uuid.UUID,
        caller_user_id: uuid.UUID,
        caller_is_room_creator: bool,
    ) -> GroupProposalTally:
        return await self._proposals.get_tally(
            chatroom_id=chatroom_id,
            proposal_id=proposal_id,
            caller_user_id=caller_user_id,
            caller_is_room_creator=caller_is_room_creator,
        )

    async def expire_due_group_proposals(
        self, *, limit: int
    ) -> Sequence[tuple[uuid.UUID, uuid.UUID, uuid.UUID]]:
        """Expire proposals past their deadline; ``(proposal, room, group)`` each.

        The worker sweep. The activation ending is the primary expiry (AC-9) and
        runs in the same transaction as the end; this catches a proposal in a room
        whose round nobody ever ended.
        """
        return await self._proposals.expire_due_now(limit=limit)

    # -- Submissions --------------------------------------------------------

    async def submit(
        self,
        *,
        project_id: uuid.UUID,
        activity_type_id: uuid.UUID,
        chatroom_id: uuid.UUID,
        producer_user_id: uuid.UUID,
        subject_user_id: uuid.UUID,
        caller_user_id: uuid.UUID | None,
        payload: dict[str, object],
        session_id: uuid.UUID | None = None,
        actor_user_id: uuid.UUID,
        actor_ip: str | None,
        request_id: uuid.UUID | None = None,
        producer_is_guest: bool = False,
    ) -> tuple[ActivitySubmission, dict[str, Any]]:
        """Returns the persisted submission and the pre-built reactive-rules signal
        payload (R30.12); the route enqueues the payload best-effort post-commit."""
        return await self._submissions.submit(
            project_id=project_id,
            activity_type_id=activity_type_id,
            chatroom_id=chatroom_id,
            producer_user_id=producer_user_id,
            subject_user_id=subject_user_id,
            caller_user_id=caller_user_id,
            payload=payload,
            session_id=session_id,
            actor_user_id=actor_user_id,
            actor_ip=actor_ip,
            request_id=request_id,
            producer_is_guest=producer_is_guest,
        )

    async def get_submission(self, submission_id: uuid.UUID) -> ActivitySubmission | None:
        return await self._submissions.get_submission(submission_id)

    async def build_activity_signal(self, *, submission_id: uuid.UUID) -> dict[str, Any] | None:
        """Assemble the reactive-rules ``workflow_signal("activity", …)`` payload
        for a submission (R30.12); returns None if the submission is gone. Callers
        (route post-commit, validation worker) enqueue the result best-effort."""
        return await self._submissions.build_activity_signal(submission_id=submission_id)

    async def record_validation(
        self, *, submission_id: uuid.UUID, result: ValidationResult, latency_ms: int | None
    ) -> bool:
        return await self._submissions.record_validation(
            submission_id=submission_id, result=result, latency_ms=latency_ms
        )

    async def record_validation_error(self, *, submission_id: uuid.UUID, error_class: str) -> bool:
        return await self._submissions.record_validation_error(
            submission_id=submission_id, error_class=error_class
        )

    async def sweep_stalled(
        self, *, ttl_seconds: int, error_class: str = "validation_timeout"
    ) -> Sequence[tuple[uuid.UUID, uuid.UUID]]:
        return await self._submissions.sweep_stalled(ttl_seconds=ttl_seconds, error_class=error_class)

    # -- Creativity judging (worker only; never a room-scoped surface) -------

    async def get_submission_for_judging(self, submission_id: uuid.UUID) -> SubmissionForJudging | None:
        return await self._submissions.get_submission_for_judging(submission_id)

    async def record_judgement(
        self,
        *,
        submission_id: uuid.UUID,
        status: JudgeStatus,
        scores: dict[str, Any] | None = None,
        reason: str | None = None,
        model: str | None = None,
    ) -> bool:
        return await self._submissions.record_judgement(
            submission_id=submission_id, status=status, scores=scores, reason=reason, model=model
        )

    async def sweep_stalled_judging(self, *, ttl_seconds: int) -> Sequence[tuple[uuid.UUID, uuid.UUID]]:
        return await self._submissions.sweep_stalled_judging(ttl_seconds=ttl_seconds)

    # -- Read model ---------------------------------------------------------

    async def list_submissions(
        self,
        *,
        chatroom_id: uuid.UUID,
        session_id: uuid.UUID | None = None,
        subject_user_id: uuid.UUID | None = None,
        limit: int,
        offset: int,
    ) -> Sequence[ActivitySubmission]:
        return await self._aggregation.list_submissions(
            chatroom_id=chatroom_id,
            session_id=session_id,
            subject_user_id=subject_user_id,
            limit=limit,
            offset=offset,
        )

    async def aggregate(
        self,
        *,
        chatroom_id: uuid.UUID,
        session_id: uuid.UUID | None = None,
        subject_user_id: uuid.UUID | None = None,
    ) -> ActivityAggregate:
        return await self._aggregation.aggregate(
            chatroom_id=chatroom_id, session_id=session_id, subject_user_id=subject_user_id
        )

    async def resolve_member_group_names(self, group_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        """Group id -> group name, for the context block's legend ([R30.43]).

        Read through ``TenancyFacade`` rather than by joining ``member_groups``:
        that table belongs to another context and [R30.09] keeps the query on the
        owning side. A group that has since been deleted is simply absent from
        the result, so its rows keep their bare code -- which is the correct
        reading of "the group that answered this is gone", and the same shape the
        label resolver already has for a departed user.

        Imported inside the method so the tenancy context stays off this module's
        import graph until a room actually has a group subject.

        An id no Member Group holds is tried as a room: a room group's id is its
        room's id ([R30.49]) and resolves to the room's name, for every caller
        (the context block and the dashboard watchlist alike).
        """
        from contexts.conversation.interfaces.facade import ConversationFacade
        from contexts.tenancy.interfaces.facade import TenancyFacade

        names = dict(await TenancyFacade(self._db).member_group_names(list(group_ids)))
        unresolved = [g for g in group_ids if g not in names]
        if unresolved:
            rooms = await ConversationFacade(self._db).get_chatrooms(unresolved)
            names.update({room_id: room.name for room_id, room in rooms.items()})
        return names

    async def list_recent_activity(self, chatroom_id: uuid.UUID, limit: int) -> Sequence[RecentActivityRow]:
        """Bounded, most-recent-first activity for the observer context provider
        (R30.10). Positional signature matches the observer dossier's call."""
        return await self._aggregation.list_recent_activity(chatroom_id=chatroom_id, limit=limit)

    # -- Observer presentation blocks ([R28.17]) ----------------------------- #
    #
    # Three read-only, room-scoped aggregates. Each takes a **resolved**
    # ``ActivityType`` rather than a key: [R30.02] lets a project-owned type and an
    # opted-in platform type share one key, so a key is not a unique handle, and
    # the caller has already put the id through ``resolve_type_for_project``
    # ([R30.33]). Passing the type also keeps the reachability gate on one path.
    #
    # Every one returns ``None`` rather than an empty figure when there is nothing
    # to count, so the caller refuses the block instead of rendering a chart that
    # asserts nobody did anything.

    async def field_coverage(
        self, *, chatroom_id: uuid.UUID, activity_type: ActivityType
    ) -> FieldCoverage | None:
        return await self._observation_aggregates.field_coverage(
            chatroom_id=chatroom_id, activity_type=activity_type
        )

    async def mandala_grid(
        self, *, chatroom_id: uuid.UUID, activity_type: ActivityType
    ) -> MandalaGrid | None:
        return await self._observation_aggregates.mandala_grid(
            chatroom_id=chatroom_id, activity_type=activity_type
        )

    async def attempt_summary(
        self,
        *,
        chatroom_id: uuid.UUID,
        activity_type: ActivityType | None = None,
        limit: int,
    ) -> AttemptSummary | None:
        return await self._observation_aggregates.attempt_summary(
            chatroom_id=chatroom_id, activity_type=activity_type, limit=limit
        )

    # -- Teacher dashboard ([R33.01]) ---------------------------------------- #

    async def current_activations_for_rooms(
        self, *, chatroom_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, ActivityActivation]:
        return await self._activation_repo.current_for_rooms(chatroom_ids)

    async def round_aggregates(self, *, activation_ids: Sequence[uuid.UUID]) -> list[RoundDashboardAggregate]:
        return await self._aggregation.round_aggregates(activation_ids=activation_ids)

    async def creativity_for_rooms(self, *, chatroom_ids: Sequence[uuid.UUID]) -> list[SubjectCreativity]:
        """Creativity means for the teacher dashboard. Owner-or-admin only: the caller gates."""
        return await self._aggregation.creativity_for_rooms(chatroom_ids=chatroom_ids)

    async def round_session_subjects(
        self, *, activation_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, set[RoundSubject]]:
        return await self._session_repo.subjects_for_activations(activation_ids)

    async def timeseries_for_rooms(
        self,
        *,
        chatroom_ids: Sequence[uuid.UUID],
        since: dt.datetime,
        bucket_seconds: int,
    ) -> list[TimeseriesBucket]:
        return await self._aggregation.timeseries_for_rooms(
            chatroom_ids=chatroom_ids, since=since, bucket_seconds=bucket_seconds
        )

    async def list_submissions_for_research_export(
        self,
        *,
        chatroom_ids: Sequence[uuid.UUID],
        created_after: dt.datetime | None = None,
        created_before: dt.datetime | None = None,
    ) -> list[ResearchExportSubmission]:
        """Submissions for the research data export ([R33.10])."""
        return await self._aggregation.list_for_research_export(
            chatroom_ids=chatroom_ids,
            created_after=created_after,
            created_before=created_before,
        )

    async def list_games_for_research_export(
        self,
        *,
        chatroom_ids: Sequence[uuid.UUID],
        created_after: dt.datetime | None = None,
        created_before: dt.datetime | None = None,
    ) -> list[ResearchExportGame]:
        """Games for the research data export ([R30.54]): public facts only."""
        return await GameRepository(self._db).list_for_research_export(
            chatroom_ids=chatroom_ids,
            created_after=created_after,
            created_before=created_before,
        )

    async def watchlist_for_rounds(
        self,
        *,
        rounds: Sequence[tuple[uuid.UUID, uuid.UUID, dt.datetime, bool]],
        roster: dict[uuid.UUID, set[tuple[uuid.UUID, str]]],
        session_subjects: dict[uuid.UUID, set[RoundSubject]],
        now_at: dt.datetime | None = None,
    ) -> list[WatchlistEntry]:
        return await self._aggregation.watchlist_for_rounds(
            rounds=rounds,
            roster=roster,
            session_subjects=session_subjects,
            now_at=now_at,
        )
