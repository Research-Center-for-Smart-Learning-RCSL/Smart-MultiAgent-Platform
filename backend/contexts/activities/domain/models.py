"""Structured-activities domain models (Chapter §30, R30.01-R30.11).

Transport- and framework-agnostic read models mirroring the DB rows, so the
service/facade never leak ORM types to the web/worker layers. Three nouns:

- :class:`ActivityType`       — a registered type (payload schema + validator
                                config), owned by a project or by the platform
                                (:class:`ActivityTypeScope`).
- :class:`ActivitySession`    — a subject's run of a type in a room; carries the
                                server-assigned monotonic ``attempt_no`` counter.
- :class:`ActivitySubmission` — the authoritative record of one scored submission.

:class:`ValidationResult` is the value object a validator returns; the service maps
it onto the submission row (it is never persisted verbatim).
"""

from __future__ import annotations

import datetime as dt
import enum
import uuid
from dataclasses import dataclass, field
from typing import Any, Final, NamedTuple


class ValidatorKind(str, enum.Enum):
    IN_PROCESS = "in_process"
    MCP = "mcp"
    WEBHOOK = "webhook"


class SessionStatus(str, enum.Enum):
    OPEN = "open"
    CLOSED = "closed"


class ActivationStatus(str, enum.Enum):
    ACTIVE = "active"
    ENDED = "ended"


class ValidationStatus(str, enum.Enum):
    PENDING = "pending"
    VALIDATED = "validated"
    ERROR = "error"


class SubjectKind(str, enum.Enum):
    """What kind of thing an :class:`ActivitySession` belongs to ([R30.39]).

    ``MEMBER_GROUP`` is derived from which subject column is set, as it always
    was. ``USER`` versus ``GUEST`` is stored (``activity_sessions.subject_kind``,
    0098), because both live in ``subject_user_id``, which no longer references
    ``users``, and no column choice tells them apart.
    """

    USER = "user"
    GUEST = "guest"
    MEMBER_GROUP = "member_group"
    # A seated agent in a game round ([R30.58], 0118). Only a game seat has one.
    AGENT = "agent"


class ProposalStatus(str, enum.Enum):
    """A group proposal's lifecycle ([R30.41]).

    ``OPEN`` is the only non-terminal value; once a proposal leaves it, it can
    never produce a submission. ``REJECTED`` means the threshold became
    unreachable, which is not the same as "somebody voted no" unless the
    configured fraction makes it so (``domain/group_consent.py``).
    """

    OPEN = "open"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"
    EXPIRED = "expired"


class VoteChoice(str, enum.Enum):
    APPROVE = "approve"
    REJECT = "reject"


class GroupKind(str, enum.Enum):
    """Which kind of group a group proposal or group session belongs to.

    ``ROOM`` is the room group ([R30.49]): its id is the chatroom id, it exists
    only while no live Member Group is bound to the room, and its members are the
    room's participants other than the creator, guests included.
    """

    MEMBER_GROUP = "member_group"
    ROOM = "room"


class ActivityTypeScope(str, enum.Enum):
    """Who owns an ``ActivityType`` ([R30.02]).

    ``PROJECT`` is the original and only pre-0076 case: the row belongs to one
    project and ``project_id`` is set. ``PLATFORM`` is a shipped example a
    platform admin installed: no owning project, reachable from a project only
    through a ``ProjectActivityTypeOptIn`` row ([R30.33]).

    Deliberately two values, mirroring ``ActivityPolicy.scope`` — a per-org layer
    would be a third value, which is a row-level concern rather than a rewrite.
    """

    PROJECT = "project"
    PLATFORM = "platform"


@dataclass(frozen=True, slots=True)
class ActivityType:
    id: uuid.UUID
    # None exactly when ``scope`` is PLATFORM; the pairing is enforced by the
    # ck_activity_types_project_scope CHECK, not only by this class.
    project_id: uuid.UUID | None
    key: str
    name: str
    payload_schema: dict[str, Any]
    validator_kind: ValidatorKind
    validator_config: dict[str, Any]
    # D-1 (research retention): NULL follows the room's normal purge; a positive
    # integer sets each submission's retain_until to created_at + retention_days.
    retention_days: int | None
    version: int
    created_at: dt.datetime
    # Presentation gates on the already-persisted ``agent_digest`` (never affect
    # what is stored, only what each channel is allowed to show).
    # expose_payload_to_agent is the master switch (no channel shows content
    # when false). echo_includes_content only takes effect when
    # expose_payload_to_agent is ALSO true: a chat message visible to humans is
    # necessarily visible to any agent reading that same transcript, so the two
    # cannot be fully independent (submission_service.py::submit's echo gate).
    expose_payload_to_agent: bool = True
    echo_includes_content: bool = False
    deleted_at: dt.datetime | None = None
    # Defaulted rather than positional so the ~150 existing construction sites
    # (tests included) keep describing the case they always described.
    scope: ActivityTypeScope = ActivityTypeScope.PROJECT
    # The consent fraction this type requires of a group ([R30.40]); ``None``
    # means individual-only, which is every type that predates 0081. Shape and
    # arithmetic live in ``domain/group_consent.py`` -- deliberately NOT in
    # ``validator_config``, which is owner-confidential ([R30.25]) while the
    # people voting must be able to see the bar they are voting against.
    group_config: dict[str, Any] | None = None
    # [R30.46]: minutes a round of this type runs before its deadline, unless the
    # room overrides it. Metadata: an edit does not bump ``version``.
    default_time_limit_minutes: int | None = None
    # Judge agent and rubric (``domain/creativity_judge.py``); ``None`` means the
    # type is not scored. Behavioural and owner-confidential like
    # ``validator_config`` ([R30.25]).
    creativity_scoring: dict[str, Any] | None = None
    # [R30.50]: present exactly when the type is a game. Behavioural like
    # ``group_config`` and shown to participants, since it states the rules.
    game_config: dict[str, Any] | None = None

    @property
    def is_game(self) -> bool:
        return self.game_config is not None

    def is_visible_to(self, project_id: uuid.UUID, *, opted_in: bool) -> bool:
        """Whether this type may be used from ``project_id`` ([R30.09], [R30.33]).

        The single expression of the tenancy rule that activation, session
        opening, and submission each used to re-type as ``project_id`` equality.
        Pure on purpose: ``opted_in`` is supplied by the caller, which is what
        keeps the rule in the domain while the opt-in lookup stays in the
        application layer (see ``application/reachability.py``).

        A platform type is never visible on ``project_id`` alone — the opt-in row
        is the authorization record, so a caller that cannot answer ``opted_in``
        cannot accidentally get a permissive answer out of this.
        """
        if self.scope is ActivityTypeScope.PLATFORM:
            return opted_in
        return self.project_id == project_id


@dataclass(frozen=True, slots=True)
class ProjectActivityTypeOptIn:
    """One project's opt-in to one platform-scoped type ([R30.33]).

    The row *is* the authorization: it is checked server-side on every room-level
    path, not merely used to filter the picker.
    """

    project_id: uuid.UUID
    activity_type_id: uuid.UUID
    enabled_by_user_id: uuid.UUID | None
    created_at: dt.datetime


@dataclass(frozen=True, slots=True)
class ActivityPolicy:
    """Platform-wide governance over an ActivityType's three privacy- and
    retention-grade fields ([R30.29]).

    For each boolean: a ``default`` that pre-fills the authoring form, and a
    ``locked`` flag that additionally forces a type to match it. For retention a
    lock would be meaninglessly rigid, so it carries an upper bound instead;
    ``retention_days_max`` of ``None`` means unbounded.

    ``scope`` exists with only one legal value in v1. The column is here so a
    per-org layer is a later row rather than a migration rewrite — the shape
    follows ``prompt_assistant_configs``, which resolves user -> org -> platform.
    """

    id: uuid.UUID | None
    scope: str
    expose_payload_to_agent_default: bool
    expose_payload_to_agent_locked: bool
    echo_includes_content_default: bool
    echo_includes_content_locked: bool
    retention_days_default: int | None
    retention_days_max: int | None
    version: int
    updated_at: dt.datetime | None = None
    updated_by_user_id: uuid.UUID | None = None


PLATFORM_SCOPE = "platform"

# What the platform behaves as before an admin has ever saved a policy ([R30.29]):
# nothing locked, no retention ceiling, and defaults matching the ActivityType
# column defaults. Installing the capability must change no existing behavior, so
# these are permissive by construction — an admin has to choose to tighten.
PERMISSIVE_POLICY = ActivityPolicy(
    id=None,
    scope=PLATFORM_SCOPE,
    expose_payload_to_agent_default=True,
    expose_payload_to_agent_locked=False,
    echo_includes_content_default=False,
    echo_includes_content_locked=False,
    retention_days_default=None,
    retention_days_max=None,
    version=0,
)


@dataclass(frozen=True, slots=True)
class ActivitySession:
    """A subject's run of a type in one round; the subject is a user or a group.

    ``subject_user_id`` and ``subject_member_group_id`` are polymorphic and
    mutually exclusive ([R30.39]): exactly one is set, enforced by the database
    CHECK ``ck_activity_sessions_one_subject`` (0081) rather than by convention
    here. Read the pair through :attr:`subject_kind`, which cannot be made to
    disagree with them.
    """

    id: uuid.UUID
    activity_type_id: uuid.UUID
    chatroom_id: uuid.UUID
    # Optional since 0081. ``None`` exactly when this is a group session -- never
    # "unknown", which the CHECK makes unrepresentable.
    subject_user_id: uuid.UUID | None
    status: SessionStatus
    created_at: dt.datetime
    closed_at: dt.datetime | None = None
    # The round this session was answered under (0077). Defaulted rather than
    # positional so the existing construction sites keep describing the case they
    # always described; ``None`` means a pre-0077 row, never a live one.
    activation_id: uuid.UUID | None = None
    # The subject's own "I am finished" declaration, independent of ``status``:
    # the participant sets and clears this, the facilitator's end-of-round sets
    # ``status``. A submission clears it (submission_service.py::submit).
    completed_at: dt.datetime | None = None
    # Set exactly when ``subject_user_id`` is not (0081). Defaulted rather than
    # positional so the existing construction sites keep describing the personal
    # case they always described.
    subject_member_group_id: uuid.UUID | None = None
    # ``subject_user_id`` is an anonymous guest's session id rather than a user's
    # (0098); read from the stored ``subject_kind``.
    subject_is_guest: bool = False
    # ``subject_user_id`` is a seated agent's id ([R30.58], 0118).
    subject_is_agent: bool = False
    # Meaningful only on a group session (0115).
    group_kind: GroupKind = GroupKind.MEMBER_GROUP

    @property
    def subject_kind(self) -> SubjectKind:
        """Whether this session belongs to a user, a guest, or a group."""
        if self.subject_member_group_id is not None:
            return SubjectKind.MEMBER_GROUP
        if self.subject_is_agent:
            return SubjectKind.AGENT
        return SubjectKind.GUEST if self.subject_is_guest else SubjectKind.USER


@dataclass(frozen=True, slots=True)
class ActivityActivation:
    id: uuid.UUID
    chatroom_id: uuid.UUID
    activity_type_id: uuid.UUID
    # Always a user, even for a delegated round ([R30.37]): an agent acts on a
    # granting teacher's authority, and that teacher is both the answerable party
    # and the recipient the per-round progress event is addressed to.
    started_by_user_id: uuid.UUID
    status: ActivationStatus
    created_at: dt.datetime
    ended_at: dt.datetime | None = None
    # The agent that called `start_activity`, or None for a human-started round.
    # A bare id: this context may not import the agents context ([R30.05]), so it
    # resolves to a name only at the route.
    started_by_agent_id: uuid.UUID | None = None
    # The limit resolved when the round started ([R30.46]) and the deadline it
    # gives; both None for a round with no limit. A later settings change does
    # not move either.
    time_limit_minutes: int | None = None
    deadline_at: dt.datetime | None = None
    # When the all-submitted wake was claimed ([R15.28]); None until then.
    completion_notified_at: dt.datetime | None = None
    # Class-visible round brief fixed at start ([R30.21]); see `domain.round_brief`.
    brief: str | None = None


@dataclass(frozen=True, slots=True)
class ActivationNotice:
    """The room system message a start or end wrote ([R30.45]).

    Carried back so the caller can publish it after its own commit: the row is
    written in the request transaction, and a ``message.created`` naming a row
    that a rollback could still undo would send clients after nothing.
    """

    message_id: uuid.UUID
    chatroom_id: uuid.UUID
    created_at: dt.datetime | None


@dataclass(frozen=True, slots=True)
class ActivityActivationStartResult:
    """The activation a start returned, and the notice it wrote.

    ``notice`` is ``None`` and ``already_running`` is true when the start
    returned an already running activation of the same type: nothing began, so
    the room is told nothing and the requested brief was not applied.
    """

    activation: ActivityActivation
    notice: ActivationNotice | None = None
    already_running: bool = False


@dataclass(frozen=True, slots=True)
class ActivityActivationEndResult:
    """The persisted activation and whether this request ended it."""

    activation: ActivityActivation
    transitioned: bool
    # Set exactly when ``transitioned``: a repeat end changed nothing.
    notice: ActivationNotice | None = None


class EndedActivation(NamedTuple):
    """One activation a bulk operation (type delete, opt-out) ended."""

    chatroom_id: uuid.UUID
    activation_id: uuid.UUID
    notice: ActivationNotice | None = None


@dataclass(frozen=True, slots=True)
class ActivitySessionCompletionResult:
    """The outcome of a participant's "I am finished" toggle.

    Carries the ``activation`` so the route can address its post-commit broadcast
    at the facilitator who started the round without a second lookup, and
    ``transitioned`` so a repeat click does not replay an event claiming the
    count moved (the shape :class:`ActivityActivationEndResult` already uses).
    """

    session: ActivitySession
    activation: ActivityActivation
    transitioned: bool


@dataclass(frozen=True, slots=True)
class ActivitySubmission:
    id: uuid.UUID
    session_id: uuid.UUID
    activity_type_id: uuid.UUID
    chatroom_id: uuid.UUID
    producer_user_id: uuid.UUID
    payload: dict[str, Any]
    attempt_no: int
    validation_status: ValidationStatus
    is_valid: bool | None
    error_class: str | None
    sub_scores: dict[str, Any]
    latency_ms: int | None
    retain_until: dt.datetime | None
    created_at: dt.datetime
    # Always computed at submit (payload-JSON fallback) and refined once a
    # validator supplies ``ValidationResult.detail``; presentation is gated by
    # the type's ``expose_payload_to_agent``/``echo_includes_content``, not here.
    agent_digest: str | None = None
    validated_at: dt.datetime | None = None
    deleted_at: dt.datetime | None = None
    # ``producer_user_id`` is an anonymous guest's session id (0098).
    producer_is_guest: bool = False
    # ``producer_user_id`` is a seated agent's id ([R30.58], 0118).
    producer_is_agent: bool = False
    # ``pending`` when creativity scoring is queued. Read by the post-commit
    # dispatch only; never serialised to the room or an agent (spec section 7).
    judge_status: str | None = None


@dataclass(frozen=True, slots=True)
class ProposalVote:
    """One pinned voter's decision on one proposal ([R30.42]).

    Readable only by the proposal's pinned voters and the room creator, and never
    by any agent: the record names people and records dissent, which is an
    accountability record for the group and the teacher rather than class
    material.
    """

    proposal_id: uuid.UUID
    user_id: uuid.UUID
    choice: VoteChoice
    created_at: dt.datetime
    # ``user_id`` is an anonymous guest's session id (0115).
    voter_is_guest: bool = False


@dataclass(frozen=True, slots=True)
class GroupProposal:
    """A payload one group member proposes and the group votes on ([R30.41]).

    ``voter_user_ids`` and ``required_approvals`` are BOTH pinned at creation and
    stored. A person added to the group mid-vote cannot be bound by a proposal
    they never saw, and a person removed does not lower a bar the group already
    agreed to clear -- so resolution reads neither the membership nor the
    fraction again.

    ``payload`` is the proposer's own text. The other members approved it; they
    did not write it, which is why the resulting submission records the proposer
    as its ``producer_user_id``.
    """

    id: uuid.UUID
    chatroom_id: uuid.UUID
    activation_id: uuid.UUID
    activity_type_id: uuid.UUID
    member_group_id: uuid.UUID
    proposer_user_id: uuid.UUID
    payload: dict[str, Any]
    voter_user_ids: tuple[uuid.UUID, ...]
    required_approvals: int
    status: ProposalStatus
    created_at: dt.datetime
    expires_at: dt.datetime
    resolved_at: dt.datetime | None = None
    submission_id: uuid.UUID | None = None
    # ``proposer_user_id`` is an anonymous guest's session id (0115).
    proposer_is_guest: bool = False
    # ``ROOM`` when ``member_group_id`` is the chatroom id ([R30.49]).
    group_kind: GroupKind = GroupKind.MEMBER_GROUP

    def may_vote(self, user_id: uuid.UUID) -> bool:
        """Whether this user holds a ballot. Membership of the group today is not
        the question -- the pin is ([R30.41])."""
        return user_id in self.voter_user_ids


@dataclass(frozen=True, slots=True)
class GroupProposalTally:
    """A proposal plus its vote counts, and the votes themselves.

    ``votes`` is empty for a caller who may not see them, so one read model
    serves both the counts (which the room may learn) and the per-person record
    (which only the pinned voters and the room creator may) without a second
    shape that could drift from this one.
    """

    proposal: GroupProposal
    approvals: int
    rejections: int
    undecided: int
    votes: tuple[ProposalVote, ...] = ()


@dataclass(frozen=True, slots=True)
class MemberGroupRef:
    """A group named to a participant so they can choose it ([R30.41]).

    Id and display name only. Membership of a group other than the caller's own
    is not disclosed by this shape, and it is deliberately not the tenancy
    context's ``MemberGroup`` -- the activities context has no business holding
    that row, only enough of it to render a picker.
    """

    id: uuid.UUID
    name: str
    kind: GroupKind = GroupKind.MEMBER_GROUP


@dataclass(frozen=True, slots=True)
class GroupRoundView:
    """One round's group state as a single caller sees it.

    Two answers that must agree with each other: the proposals this caller may
    read, and the groups this caller could propose FOR. Computed together
    because both derive from the same intersection (live group of the room's
    project, bound to this room, caller is a member) -- answering them in two
    reads let the panel offer a group whose proposal it was not allowed to see.
    """

    proposals: tuple[GroupProposalTally, ...]
    eligible_groups: tuple[MemberGroupRef, ...]


@dataclass(frozen=True, slots=True)
class GroupProposalResolution:
    """What resolving a proposal produced.

    ``submission`` is set only on acceptance; ``transitioned`` is false when the
    call found the proposal already resolved, so a repeat vote does not replay a
    broadcast claiming the count moved (the shape
    :class:`ActivityActivationEndResult` already uses).
    """

    tally: GroupProposalTally
    transitioned: bool
    submission: ActivitySubmission | None = None
    signal_payload: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class ValidationResult:
    """A validator's verdict for one submission (not persisted verbatim)."""

    is_valid: bool
    error_class: str | None = None
    sub_scores: dict[str, Any] = field(default_factory=dict)
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class RecentActivityRow:
    """A denormalized recent-submission row for the observer context provider
    (R30.10): the deterministic facts a diagnostic agent reads, joined from
    submission + session + type."""

    created_at: dt.datetime
    # Polymorphic with ``subject_member_group_id`` below, exactly as the session
    # row it is joined from ([R30.39]): ``None`` here means the row belongs to a
    # group, never that the subject is unknown.
    subject_user_id: uuid.UUID | None
    attempt_no: int
    type_key: str
    validation_status: ValidationStatus
    is_valid: bool | None
    error_class: str | None
    agent_digest: str | None = None
    expose_payload_to_agent: bool = True
    # Whether ``agent_digest`` came from a validator's ``detail`` rather than from
    # the payload-dump fallback. Load-bearing for the context block, which tells
    # the model that a row's trailing text is the participant's own words: once a
    # type adopts a validator that describes the submission instead of quoting it,
    # that promise would be false for those rows. Derived at read time rather than
    # stored, so it is also correct for every row written before the distinction
    # existed. Carries no submission content either way.
    digest_is_computed: bool = False
    # Set exactly when ``subject_user_id`` is not. Defaulted so every existing
    # construction site keeps describing a personal row.
    subject_member_group_id: uuid.UUID | None = None
    # ``(field, value)`` the type's ``quote_fields`` names, already one-lined and
    # capped (``domain/quote_fields.py``). Set only on a computed-digest row of a
    # type that exposes payloads; the only participant words this row carries.
    quoted: tuple[tuple[str, str], ...] = ()

    @property
    def subject_kind(self) -> SubjectKind:
        return SubjectKind.MEMBER_GROUP if self.subject_member_group_id is not None else SubjectKind.USER


@dataclass(frozen=True, slots=True)
class PolicyImpact:
    """What a candidate policy would block.

    ``violating_types`` counts live types it would refuse to activate.
    ``violating_activations`` counts activities running *right now* whose type
    it would refuse: enforcement happens at authoring and at activation start,
    so tightening a policy does not stop a class already under way, and an admin
    tightening for a consent reason needs to see that before saving.

    ``approximate`` is true when either scan hit its bound, so the counts are
    floors rather than silently truncated totals — a governance preview that
    quietly under-reported would be worse than none.
    """

    violating_types: int
    violating_activations: int
    approximate: bool


@dataclass(frozen=True, slots=True)
class ActivityAggregate:
    """Per subject/session/room read model (R30.10): counts, error-class
    distribution, and latency statistics from a single grouped query."""

    total: int
    valid_count: int
    error_count: int
    pending_count: int
    error_class_histogram: dict[str, int]
    latency_avg_ms: float | None
    latency_min_ms: int | None
    latency_max_ms: int | None


#: ``sub_scores`` key under which a validator records **which** declared properties
#: a submission answered, as a JSON array of property names ([R28.17]). Declared
#: here rather than beside the validator that writes it: the coverage aggregates
#: read the key in SQL, and ``contexts/activities`` must not import ``app.plugins``.
#: A submission without it has no coverage to report — which is the mid-course
#: upgrade case, not an error.
FILLED_FIELDS_SUB_SCORE = "filled_fields"

#: Upper bound on the declared properties a coverage aggregate will tally. The
#: query builds one aggregate per field, so an unbounded schema would build an
#: unbounded statement. Well above any worksheet: the shipped nine-cell mandala is
#: the widest example type, and a form with more boxes than this is not something a
#: single figure could render legibly anyway.
MAX_COVERAGE_FIELDS = 64


@dataclass(frozen=True, slots=True)
class FieldCoverageCell:
    """One declared property and how many counted submissions answered it.

    ``title`` is the owner-authored schema title, falling back to the property
    name. Both are owner-authored; **no participant value is carried here** —
    the aggregate that builds these reads field *names* only ([R28.18]).
    """

    name: str
    title: str
    filled: int


@dataclass(frozen=True, slots=True)
class FieldCoverage:
    """Per-field answer counts for one activity type in one room ([R28.17]).

    ``submissions_counted`` is the denominator and it counts **submissions, not
    participants**: a coverage figure over this data cannot say what fraction of a
    class did anything, because only submissions carrying ``filled_fields`` are in
    scope at all and the room has no roster ([R28.18]).

    ``cells`` is in the schema's declared order (``x-order`` where present).
    """

    type_key: str
    type_name: str
    submissions_counted: int
    cells: tuple[FieldCoverageCell, ...]


@dataclass(frozen=True, slots=True)
class MandalaGrid:
    """:class:`FieldCoverage` for a nine-property type, laid out three by three.

    A separate read model rather than a flag on ``FieldCoverage`` because the
    nine-property requirement is an invariant of *this* shape: ``rows`` is always
    three rows of three, so a renderer never has to handle a ragged grid.
    """

    type_key: str
    type_name: str
    submissions_counted: int
    rows: tuple[tuple[FieldCoverageCell, ...], ...]


@dataclass(frozen=True, slots=True)
class AttemptSummaryRow:
    """One participant's attempt record, addressed by truncated code ([R28.18]).

    ``attempts`` is the highest attempt number reached within a **single** session,
    not a total across sessions: attempt numbers are per session, so a participant
    who tried twice in each of two rounds reports 2, not 4.
    """

    subject_code: str
    attempts: int
    submissions: int
    latest_outcome: str
    latest_error_class: str | None


@dataclass(frozen=True, slots=True)
class AttemptSummary:
    """Room-scoped attempt records, newest activity first ([R28.17]).

    ``truncated`` says the limit cut the listing short. Reported rather than
    silently dropped: a table that stops at its cap with no sign of it reads as a
    complete record of the room, which is the one thing this data is not.
    """

    type_key: str | None
    type_name: str | None
    submissions_counted: int
    rows: tuple[AttemptSummaryRow, ...]
    truncated: bool


@dataclass(frozen=True, slots=True)
class RoundDashboardAggregate:
    """Current-round submission totals for one activation."""

    activation_id: uuid.UUID
    total_submissions: int
    valid_count: int
    last_valid_submission_at: dt.datetime | None


@dataclass(frozen=True, slots=True)
class SubjectCreativity:
    """One subject's creativity scores in one room (research data integrity spec, section 5).

    Each mean is over the subject's latest scored attempt per activation, so
    resubmitting within a round replaces that round's score rather than adding
    one. ``last_status`` and ``last_reason`` describe the subject's latest
    attempt of a scored type, which tells the teacher why a mean is missing.
    """

    chatroom_id: uuid.UUID
    subject_id: uuid.UUID
    scored_rounds: int
    fluency: float | None
    flexibility: float | None
    originality: float | None
    convergence: float | None
    last_status: str | None
    last_reason: str | None


@dataclass(frozen=True, slots=True)
class RoundSubjectCount:
    """Valid submission count for one subject in one activation."""

    activation_id: uuid.UUID
    subject_kind: SubjectKind
    subject_id: uuid.UUID
    valid_count: int
    last_valid_submission_at: dt.datetime | None


@dataclass(frozen=True, slots=True)
class RoundSubject:
    """A subject who opened a session in an activation."""

    subject_kind: SubjectKind
    subject_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class WatchlistEntry:
    """A present current-round subject and whether the teacher should check in."""

    chatroom_id: uuid.UUID
    subject_kind: SubjectKind
    subject_id: uuid.UUID
    valid_count: int
    last_valid_submission_at: dt.datetime | None
    needs_attention: bool
    reason: str | None


@dataclass(frozen=True, slots=True)
class TimeseriesBucket:
    """One time bucket of valid submissions for a room ([R33.01])."""

    chatroom_id: uuid.UUID
    bucket: dt.datetime
    count: int


@dataclass(frozen=True, slots=True)
class SubmissionForJudging:
    """What the judge job needs about one submission, under the definition it was
    submitted under: its revision where one exists, else the type's current one."""

    id: uuid.UUID
    chatroom_id: uuid.UUID
    project_id: uuid.UUID | None
    payload: dict[str, Any]
    judge_status: str | None
    payload_schema: dict[str, Any]
    creativity_scoring: dict[str, Any] | None


@dataclass(frozen=True, slots=True)
class ResearchExportSubmission:
    """Projection for the research data export ([R33.10])."""

    chatroom_id: uuid.UUID
    subject_user_id: uuid.UUID | None
    subject_member_group_id: uuid.UUID | None
    activity_type_key: str
    attempt_no: int
    is_valid: bool | None
    error_class: str | None
    latency_ms: int | None
    created_at: dt.datetime | None
    payload: dict[str, Any] = field(default_factory=dict)
    sub_scores: dict[str, Any] = field(default_factory=dict)
    #: ``user``, ``guest`` or ``group``. A guest's ``subject_user_id`` is its guest
    #: session id, which its messages carry too, so both get one code.
    subject_kind: str = "user"
    #: The properties the type's payload schema declares, in declared order
    #: (``x-order``, see ``property_order``).
    payload_fields: tuple[str, ...] = ()
    #: Keys are unique only per project and among live types, so two types in one
    #: export may share one.
    activity_type_id: uuid.UUID | None = None
    #: ``None`` where the version cannot be proven (Q-7, migration 0108).
    type_version: int | None = None
    #: Both ``None`` for a type without creativity scoring.
    judge_status: str | None = None
    judge_scores: dict[str, Any] | None = None
    #: The round the submission was answered under ([R33.10]); all ``None`` for
    #: a pre-0077 session, which has no activation.
    activation_id: uuid.UUID | None = None
    round_started_at: dt.datetime | None = None
    round_brief: str | None = None


@dataclass(frozen=True, slots=True)
class ResearchExportGameMove:
    """One committed turn of a game as the research export records it ([R30.54]).

    ``added`` and ``removed`` are the face values of sets that were on the table, so
    they are public by construction. A draw carries none, and no field names a tile
    that stayed in a rack.
    """

    n: int
    seat: int
    turn: int
    kind: str
    automatic: bool
    placed: int
    added: tuple[tuple[str, ...], ...]
    removed: tuple[tuple[str, ...], ...]
    created_at: dt.datetime
    penalty: bool = False
    # Parallel to ``added`` and ``removed`` ("lr", "tb" or None); empty when no set has one.
    added_structures: tuple[str | None, ...] = ()
    removed_structures: tuple[str | None, ...] = ()


@dataclass(frozen=True, slots=True)
class ResearchExportGameAttempt:
    """One play refused for a rule of the game ([R30.53]).

    ``proposed`` is the whole table the player proposed, as face values. It holds
    tiles already on the table and tiles the player chose to place from their own
    rack: the engine refuses a proposal naming any other tile before a rule of the
    game is checked, so no such proposal is ever recorded.
    """

    n: int
    seat: int
    turn: int
    code: str
    set_index: int | None
    proposed: tuple[tuple[str, ...], ...]
    created_at: dt.datetime
    proposed_structures: tuple[str | None, ...] = ()


@dataclass(frozen=True, slots=True)
class ResearchExportGame:
    """One finished or running game for the research export ([R30.54]).

    The seats are the people the game was dealt to, in seat order. Racks, the pile and
    the seed never leave the repository.
    """

    chatroom_id: uuid.UUID
    activation_id: uuid.UUID
    activity_type_key: str
    status: str
    end_reason: str | None
    turns: int
    dismantles_used: int
    config: dict[str, Any]
    lexicon_version: str
    created_at: dt.datetime
    finished_at: dt.datetime | None
    #: ``(subject id, kind)`` per seat, indexed by seat number, the kind being
    #: ``user``, ``guest`` or ``agent``; ``None`` for a seat whose person was
    #: erased. A guest's id is its session id, the same one its messages carry, so
    #: one code joins the game to the transcript.
    seats: tuple[tuple[uuid.UUID, str] | None, ...]
    moves: tuple[ResearchExportGameMove, ...]
    deal_set: str | None = None
    deal: str | None = None
    attempts: tuple[ResearchExportGameAttempt, ...] = ()


@dataclass(frozen=True, slots=True)
class ProposalStateRow:
    """One group proposal of a round as agents may see it ([R30.42] amended, [R30.44]).

    Counts and outcome only. There is deliberately no proposer, no voter id and
    no payload field, so nothing built from this type can carry one.
    """

    member_group_id: uuid.UUID
    status: ProposalStatus
    approvals: int
    rejections: int
    undecided: int
    required_approvals: int
    created_at: dt.datetime
    resolved_at: dt.datetime | None = None


@dataclass(frozen=True, slots=True)
class GroupSubmissionState:
    """A group that has submitted in a round, and how often."""

    member_group_id: uuid.UUID
    submissions: int
    last_submitted_at: dt.datetime | None


@dataclass(frozen=True, slots=True)
class RoomGameState:
    """What a room's agents are told about a running game ([R30.54]).

    Every seat's tiles, as human readers see them ([R30.52]), with the tile ids a
    seated agent's move names. The pile is a number and no staged arrangement is
    carried, so nothing built from this type can show a tile of the pile.
    """

    status: str
    end_reason: str | None
    turn: int
    #: The subject id of the seat to move; ``None`` once the game has finished.
    to_move: uuid.UUID | None
    turn_deadline: dt.datetime
    pile_count: int
    dismantles_used: int
    max_dismantles: int | None
    max_dismantles_per_turn: int | None
    unit: str
    min_set_size: int
    #: ``(subject id, tiles held)`` in seat order.
    racks: tuple[tuple[uuid.UUID, int], ...]
    table: tuple[tuple[str, ...], ...]
    #: How many of the latest turns, in a row, placed nothing (draws and passes,
    #: refused plays and clock-outs included), and how many of the latest turns in a
    #: row ran out of time. Counted over the recent moves only, so a floor, not a total.
    turns_without_play: int = 0
    clock_outs_in_a_row: int = 0
    #: Whether component sets are judged on order and structure, and, parallel to
    #: ``table`` when they are, each set's structure ("lr", "tb" or None).
    placement: bool = False
    table_structures: tuple[str | None, ...] = ()
    #: ``(tile id, face)`` per tile, parallel to ``table`` and to ``racks``.
    table_tiles: tuple[tuple[tuple[int, str], ...], ...] = ()
    hands: tuple[tuple[tuple[int, str], ...], ...] = ()
    #: The subject ids of the seats agents hold ([R30.58]).
    agent_seats: frozenset[uuid.UUID] = frozenset()


@dataclass(frozen=True, slots=True)
class GameTurnDue:
    """A running game whose turn an agent seat holds ([R30.58])."""

    chatroom_id: uuid.UUID
    activation_id: uuid.UUID
    version: int
    turn: int
    agent_id: uuid.UUID
    turn_deadline: dt.datetime
    #: Whether a two-tile set must name its structure ([R30.55]).
    placement: bool = False


@dataclass(frozen=True, slots=True)
class RoomActivityState:
    """What a room's agents are told about its activity ([R30.44]).

    ``activation`` is the running round, else the most recently ended one, else
    ``None`` when the room has never run an activity. The proposal and
    submission rows describe that activation only.
    """

    activation: ActivityActivation | None
    activity_type: ActivityType | None = None
    open_proposals: tuple[ProposalStateRow, ...] = ()
    settled_proposals: tuple[ProposalStateRow, ...] = ()
    submitted_groups: tuple[GroupSubmissionState, ...] = ()
    #: Taken when the state was read, so elapsed and remaining minutes agree.
    observed_at: dt.datetime | None = None
    #: An individual activity's submission progress among connected
    #: participants, room creator excluded; ``None`` when presence is unavailable
    #: or the activity is a group one ([R30.44]).
    connected_progress: ConnectedProgress | None = None
    #: The room's group work runs as one room group ([R30.49]).
    room_group: bool = False
    #: The running game of a game type; ``None`` for every other activity.
    game: RoomGameState | None = None
    #: While no round runs, the agents the room creator seated in game rounds
    #: ([R30.58]), so an agent counting seats before a game knows they take some.
    seated_agents: tuple[uuid.UUID, ...] = ()


#: [R30.46] bounds, mirrored by the 0106 CHECKs.
TIME_LIMIT_MINUTES_RANGE: Final = (1, 180)


class Keep(enum.Enum):
    """An update argument meaning "leave the stored value as it is"."""

    KEEP = "keep"


@dataclass(frozen=True, slots=True)
class ConnectedProgress:
    """Who is connected now and how many of them have a valid submission.

    A count over the live connection set, not attendance: a student who left is
    in neither number ([R15.28]).
    """

    connected: int
    submitted: int

    @property
    def complete(self) -> bool:
        return self.connected > 0 and self.submitted >= self.connected


@dataclass(frozen=True, slots=True)
class PlatformActivityEvent:
    """A claimed deadline or all-submitted fact, ready to wake the room's agents ([R15.28]).

    ``notice`` holds counts and the activity name only, never participant text.
    """

    chatroom_id: uuid.UUID
    activation_id: uuid.UUID
    activity_type_id: uuid.UUID
    notice: str


__all__ = [
    "FILLED_FIELDS_SUB_SCORE",
    "MAX_COVERAGE_FIELDS",
    "PERMISSIVE_POLICY",
    "PLATFORM_SCOPE",
    "TIME_LIMIT_MINUTES_RANGE",
    "ActivationNotice",
    "ActivationStatus",
    "ActivityActivation",
    "ActivityActivationEndResult",
    "ActivityActivationStartResult",
    "ActivityAggregate",
    "ActivityPolicy",
    "ActivitySession",
    "ActivitySessionCompletionResult",
    "ActivitySubmission",
    "ActivityType",
    "ActivityTypeScope",
    "AttemptSummary",
    "AttemptSummaryRow",
    "ConnectedProgress",
    "EndedActivation",
    "FieldCoverage",
    "FieldCoverageCell",
    "GroupKind",
    "GroupProposal",
    "GroupProposalResolution",
    "GroupProposalTally",
    "GroupSubmissionState",
    "Keep",
    "MandalaGrid",
    "PlatformActivityEvent",
    "PolicyImpact",
    "ProjectActivityTypeOptIn",
    "ProposalStateRow",
    "ProposalStatus",
    "ProposalVote",
    "RecentActivityRow",
    "ResearchExportSubmission",
    "RoomActivityState",
    "RoundDashboardAggregate",
    "RoundSubject",
    "RoundSubjectCount",
    "SessionStatus",
    "SubjectKind",
    "TimeseriesBucket",
    "ValidationResult",
    "ValidationStatus",
    "ValidatorKind",
    "VoteChoice",
    "WatchlistEntry",
]
