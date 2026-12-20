"""SQLAlchemy Core tables for the activities context (Chapter §30).

DDL is owned by ``alembic/versions/0049_activities.py``. This module exists so
the shared_kernel db registry can import the bindings; every column type
(especially the PG ENUMs, referenced with ``create_type=False``) matches that
migration verbatim (the ORM enum/type-match rule).
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

from shared_kernel.db import metadata

_validator_kind = pg.ENUM("in_process", "mcp", "webhook", name="validator_kind", create_type=False)
_validation_status = pg.ENUM("pending", "validated", "error", name="validation_status", create_type=False)
_session_status = pg.ENUM("open", "closed", name="session_status", create_type=False)
_activation_status = pg.ENUM("active", "ended", name="activation_status", create_type=False)

activity_types = sa.Table(
    "activity_types",
    metadata,
    sa.Column("id", pg.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
    # NULL exactly when scope='platform' — 0076 pairs the two with a CHECK, so a
    # half-converted row cannot exist.
    sa.Column(
        "project_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=True,
    ),
    # 'project' | 'platform' (0076). Text + CHECK rather than a PG ENUM, matching
    # activity_policies.scope: adding a scope stays a code change, not a migration
    # against a type other tables reference.
    sa.Column("scope", sa.Text, nullable=False, server_default=sa.text("'project'")),
    sa.Column("key", sa.Text, nullable=False),
    sa.Column("name", sa.Text, nullable=False),
    sa.Column("payload_schema", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column("validator_kind", _validator_kind, nullable=False),
    sa.Column("validator_config", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column("retention_days", sa.Integer, nullable=True),
    sa.Column("version", sa.Integer, nullable=False, server_default=sa.text("1")),
    sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
    # Presentation gates on ActivitySubmission.agent_digest — 0065. Not fully
    # independent: echo_includes_content only takes effect when
    # expose_payload_to_agent is also true (submission_service.py::submit).
    sa.Column("expose_payload_to_agent", sa.Boolean, nullable=False, server_default=sa.text("true")),
    sa.Column("echo_includes_content", sa.Boolean, nullable=False, server_default=sa.text("false")),
    sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
    # NULL means individual-only, which is every type that predates 0081 ([R30.40]).
    # A behavioural definition field like payload_schema: an edit bumps `version`
    # and is refused while an activation of the type is live, so a consent
    # threshold never changes under a vote in progress.
    sa.Column("group_config", pg.JSONB, nullable=True),
    # [R30.46], migration 0106. Metadata, not a behavioural definition: an edit
    # does not bump `version`, and a running activation keeps its own snapshot.
    sa.Column("default_time_limit_minutes", sa.Integer, nullable=True),
    # Judge agent and rubric (0109). Behavioural and owner-confidential like
    # validator_config ([R30.25]); NULL means the type is not scored.
    sa.Column("creativity_scoring", pg.JSONB, nullable=True),
    # [R30.50], migration 0116. NULL for every type that is not a game. Behavioural
    # like group_config, and shown to participants because it states the rules.
    sa.Column("game_config", pg.JSONB, nullable=True),
)

# A room creator's per-type override ([R30.46], 0106). A NULL limit is an explicit
# "no limit"; a missing row falls back to the type default.
chatroom_activity_time_limits = sa.Table(
    "chatroom_activity_time_limits",
    metadata,
    sa.Column(
        "chatroom_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("chatrooms.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column(
        "activity_type_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("activity_types.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column("time_limit_minutes", sa.Integer, nullable=True),
    sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
)

activity_sessions = sa.Table(
    "activity_sessions",
    metadata,
    sa.Column("id", pg.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
    sa.Column(
        "activity_type_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("activity_types.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column(
        "chatroom_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("chatrooms.id", ondelete="CASCADE"),
        nullable=False,
    ),
    # Exactly one of the two subject columns is set -- 0081's
    # ck_activity_sessions_one_subject, which replaced this column's NOT NULL
    # rather than merely removing it ([R30.39]). Holds a users.id or, for an
    # anonymous guest, a guest_sessions.id, so it carries no ForeignKey (0098);
    # `subject_kind` says which.
    sa.Column("subject_user_id", pg.UUID(as_uuid=True), nullable=True),
    # 'user' | 'guest' (0098): the kind of PERSON in `subject_user_id`. Text +
    # CHECK, like `scope`. Meaningless on a group row, which is identified by
    # `subject_member_group_id` and keeps the default -- storing 'member_group'
    # would need a CHECK pre-0098 code violates (see the migration).
    sa.Column("subject_kind", sa.Text, nullable=False, server_default=sa.text("'user'")),
    # Deliberately NO ForeignKey to `member_groups`: that table belongs to the
    # tenancy context and [R30.09] forbids the cross-context join a constraint
    # would invite (the shape `activity_activations.started_by_agent_id` uses).
    sa.Column("subject_member_group_id", pg.UUID(as_uuid=True), nullable=True),
    # On a group session, 'member_group' or 'room' (0115); personal rows keep the default.
    sa.Column("group_kind", sa.Text, nullable=False, server_default=sa.text("'member_group'")),
    # The round this session was answered under -- 0077. NULL only for
    # pre-0077 rows; every writer sets it, which is a writer invariant rather
    # than a schema one (a NOT NULL would need activations invented for history).
    sa.Column(
        "activation_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("activity_activations.id", ondelete="CASCADE"),
        nullable=True,
    ),
    sa.Column("status", _session_status, nullable=False, server_default=sa.text("'open'::session_status")),
    sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
    sa.Column("closed_at", sa.TIMESTAMP(timezone=True), nullable=True),
    # The subject's own "I am finished" declaration -- 0077. Deliberately not
    # `status`, which answers whether the session can still take submissions and
    # is driven by the facilitator ending the round.
    sa.Column("completed_at", sa.TIMESTAMP(timezone=True), nullable=True),
)

activity_activations = sa.Table(
    "activity_activations",
    metadata,
    sa.Column("id", pg.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
    sa.Column(
        "chatroom_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("chatrooms.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column(
        "activity_type_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("activity_types.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column(
        "started_by_user_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column(
        "status",
        _activation_status,
        nullable=False,
        server_default=sa.text("'active'::activation_status"),
    ),
    sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
    sa.Column("ended_at", sa.TIMESTAMP(timezone=True), nullable=True),
    # Delegated activity control ([R30.37], migration 0078). Deliberately NO
    # ForeignKey to `agents`: this context must not couple to the agents context,
    # in imports ([R30.05], pinned by tests/unit/test_activities_no_agents_import.py)
    # or in the schema. A deleted agent leaves an id that resolves to nothing,
    # which is the correct reading of "the agent that started this is gone".
    sa.Column("started_by_agent_id", pg.UUID(as_uuid=True), nullable=True),
    # Snapshot of the limit resolved at start ([R30.46], 0106); NULL together
    # with deadline_at (a CHECK) when the round has no limit.
    sa.Column("time_limit_minutes", sa.Integer, nullable=True),
    sa.Column("deadline_at", sa.TIMESTAMP(timezone=True), nullable=True),
    # Once-claims for the platform wakes ([R15.28]): set by the guarded UPDATE that
    # wins, so a second sweep or submission cannot wake the teacher again.
    sa.Column("deadline_notified_at", sa.TIMESTAMP(timezone=True), nullable=True),
    sa.Column("completion_notified_at", sa.TIMESTAMP(timezone=True), nullable=True),
    # Round brief (0114): class-visible plain text fixed at start, at most 200
    # characters by a CHECK; normalised by `domain.round_brief`.
    sa.Column("brief", sa.Text, nullable=True),
)

activity_submissions = sa.Table(
    "activity_submissions",
    metadata,
    sa.Column("id", pg.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
    sa.Column(
        "session_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("activity_sessions.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column(
        "activity_type_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("activity_types.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column(
        "chatroom_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("chatrooms.id", ondelete="CASCADE"),
        nullable=False,
    ),
    # A users.id or a guest_sessions.id, told apart by `producer_kind` (0098).
    sa.Column("producer_user_id", pg.UUID(as_uuid=True), nullable=False),
    # 'user' | 'guest' (0098).
    sa.Column("producer_kind", sa.Text, nullable=False, server_default=sa.text("'user'")),
    sa.Column("payload", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column("attempt_no", sa.Integer, nullable=False),
    sa.Column(
        "validation_status",
        _validation_status,
        nullable=False,
        server_default=sa.text("'pending'::validation_status"),
    ),
    sa.Column("is_valid", sa.Boolean, nullable=True),
    sa.Column("error_class", sa.Text, nullable=True),
    sa.Column("sub_scores", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column("latency_ms", sa.Integer, nullable=True),
    sa.Column("retain_until", sa.TIMESTAMP(timezone=True), nullable=True),
    sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
    # Agent-visible digest of ``payload`` — 0065; NULL only for pre-migration rows.
    sa.Column("agent_digest", sa.Text, nullable=True),
    sa.Column("validated_at", sa.TIMESTAMP(timezone=True), nullable=True),
    sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
    # The type's version at insert (0108). NULL only for a pre-0108 row of a type
    # that had already been bumped, where the version cannot be proven (Q-7).
    sa.Column("type_version", sa.Integer, nullable=True),
    # Creativity scoring (0109). NULL status: the type is not scored. Text +
    # CHECK, like `scope`. Never on a room-scoped surface (spec section 5).
    sa.Column("judge_status", sa.Text, nullable=True),
    sa.Column("judge_scores", pg.JSONB, nullable=True),
    sa.Column("judge_reason", sa.Text, nullable=True),
    sa.Column("judged_at", sa.TIMESTAMP(timezone=True), nullable=True),
)

# One immutable row per definition a type has had (0108). Written by the type
# repository on create and on every version bump; never updated. Internal only:
# no route reads it ([R30.25]).
activity_type_revisions = sa.Table(
    "activity_type_revisions",
    metadata,
    sa.Column(
        "activity_type_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("activity_types.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column("version", sa.Integer, primary_key=True),
    sa.Column("payload_schema", pg.JSONB, nullable=False),
    sa.Column("validator_kind", _validator_kind, nullable=False),
    sa.Column("validator_config", pg.JSONB, nullable=False),
    sa.Column("group_config", pg.JSONB, nullable=True),
    sa.Column("creativity_scoring", pg.JSONB, nullable=True),
    sa.Column("game_config", pg.JSONB, nullable=True),
    sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
    sa.Column(
        "created_by",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    ),
)


activity_policies = sa.Table(
    "activity_policies",
    metadata,
    sa.Column("id", pg.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
    # Only 'platform' is legal in v1; the column exists so a per-org row is an
    # insert rather than a migration (0075).
    sa.Column("scope", sa.Text, nullable=False, server_default=sa.text("'platform'")),
    sa.Column("expose_payload_to_agent_default", sa.Boolean, nullable=False, server_default=sa.text("true")),
    sa.Column("expose_payload_to_agent_locked", sa.Boolean, nullable=False, server_default=sa.text("false")),
    sa.Column("echo_includes_content_default", sa.Boolean, nullable=False, server_default=sa.text("false")),
    sa.Column("echo_includes_content_locked", sa.Boolean, nullable=False, server_default=sa.text("false")),
    sa.Column("retention_days_default", sa.Integer, nullable=True),
    sa.Column("retention_days_max", sa.Integer, nullable=True),
    sa.Column("version", sa.Integer, nullable=False, server_default=sa.text("1")),
    sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
    sa.Column(
        "updated_by_user_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    ),
)


project_activity_type_optins = sa.Table(
    "project_activity_type_optins",
    metadata,
    sa.Column(
        "project_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("projects.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column(
        "activity_type_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("activity_types.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    # SET NULL, not CASCADE: deleting the admin who enabled a type must not
    # silently revoke a project's access to it mid-course.
    sa.Column(
        "enabled_by_user_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    ),
    sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
)


activity_group_proposals = sa.Table(
    "activity_group_proposals",
    metadata,
    sa.Column("id", pg.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
    sa.Column(
        "chatroom_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("chatrooms.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column(
        "activation_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("activity_activations.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column(
        "activity_type_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("activity_types.id", ondelete="CASCADE"),
        nullable=False,
    ),
    # No FK, for the reason activity_sessions.subject_member_group_id carries none.
    sa.Column("member_group_id", pg.UUID(as_uuid=True), nullable=False),
    # A user's or a guest session's id, said by `proposer_kind`; no FK since 0115
    # for the reason 0098 dropped the one on activity_sessions.subject_user_id.
    sa.Column("proposer_user_id", pg.UUID(as_uuid=True), nullable=False),
    sa.Column("proposer_kind", sa.Text, nullable=False, server_default=sa.text("'user'")),
    # 'member_group', or 'room' when member_group_id is the chatroom id ([R30.49]).
    sa.Column("group_kind", sa.Text, nullable=False, server_default=sa.text("'member_group'")),
    sa.Column("payload", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
    # The voter set pinned at creation, and the bar computed from it ([R30.41]).
    # Both stored, so resolution needs no membership re-read and a mid-vote
    # membership change moves neither.
    sa.Column("voter_user_ids", pg.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
    sa.Column("required_approvals", sa.Integer, nullable=False),
    # Text + CHECK rather than a PG ENUM, matching activity_types.scope: adding a
    # terminal status stays a code change, not a migration against a shared type.
    sa.Column("status", sa.Text, nullable=False, server_default=sa.text("'open'")),
    sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
    sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=False),
    sa.Column("resolved_at", sa.TIMESTAMP(timezone=True), nullable=True),
    sa.Column(
        "submission_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("activity_submissions.id", ondelete="SET NULL"),
        nullable=True,
    ),
)

activity_group_proposal_votes = sa.Table(
    "activity_group_proposal_votes",
    metadata,
    sa.Column(
        "proposal_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("activity_group_proposals.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    # A user's or a guest session's id, said by `voter_kind` (0115).
    sa.Column("user_id", pg.UUID(as_uuid=True), primary_key=True),
    sa.Column("voter_kind", sa.Text, nullable=False, server_default=sa.text("'user'")),
    sa.Column("choice", sa.Text, nullable=False),
    sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
)


__all__ = [
    "activity_activations",
    "activity_group_proposal_votes",
    "activity_group_proposals",
    "activity_policies",
    "activity_sessions",
    "activity_submissions",
    "activity_types",
    "project_activity_type_optins",
]


# Chinese Rummy ([R30.51]), migration 0116. One game per activation. ``tiles``,
# ``pile`` and every hand are server-only: no read model may expose them whole.
activity_games = sa.Table(
    "activity_games",
    metadata,
    sa.Column("id", pg.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
    sa.Column(
        "activation_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("activity_activations.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    ),
    sa.Column("status", sa.Text, nullable=False, server_default=sa.text("'active'")),
    sa.Column("end_reason", sa.Text, nullable=True),
    sa.Column("version", sa.Integer, nullable=False, server_default=sa.text("0")),
    sa.Column("config", pg.JSONB, nullable=False),
    sa.Column("lexicon_version", sa.Text, nullable=False),
    sa.Column("seed", sa.BigInteger, nullable=False),
    sa.Column("tiles", pg.JSONB, nullable=False),
    sa.Column("pile", pg.JSONB, nullable=False),
    sa.Column("table_sets", pg.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
    sa.Column("seat", sa.Integer, nullable=False, server_default=sa.text("0")),
    sa.Column("turn", sa.Integer, nullable=False, server_default=sa.text("1")),
    sa.Column("turn_deadline", sa.TIMESTAMP(timezone=True), nullable=False),
    sa.Column("dismantles_used", sa.Integer, nullable=False, server_default=sa.text("0")),
    sa.Column("passes_in_row", sa.Integer, nullable=False, server_default=sa.text("0")),
    sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
    sa.Column("finished_at", sa.TIMESTAMP(timezone=True), nullable=True),
    # Migration 0117: the fixed deal the game was dealt from, both null for a random deal.
    sa.Column("deal_set", sa.Text, nullable=True),
    sa.Column("deal", sa.Text, nullable=True),
)

activity_game_hands = sa.Table(
    "activity_game_hands",
    metadata,
    sa.Column(
        "game_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("activity_games.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column("seat", sa.Integer, primary_key=True),
    sa.Column(
        "session_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("activity_sessions.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("tiles", pg.JSONB, nullable=False),
)

activity_game_moves = sa.Table(
    "activity_game_moves",
    metadata,
    sa.Column(
        "game_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("activity_games.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column("n", sa.Integer, primary_key=True),
    sa.Column("seat", sa.Integer, nullable=False),
    sa.Column("turn", sa.Integer, nullable=False),
    sa.Column("kind", sa.Text, nullable=False),
    sa.Column("automatic", sa.Boolean, nullable=False, server_default=sa.text("false")),
    sa.Column("added", pg.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
    sa.Column("removed", pg.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
    sa.Column("placed", sa.Integer, nullable=False, server_default=sa.text("0")),
    sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
    sa.Column("penalty", sa.Boolean, nullable=False, server_default=sa.text("false")),
)

# Plays refused for a rule of the game ([R30.53]), migration 0117. ``proposed`` holds
# only tiles already on the table or chosen from the rack for it.
activity_game_attempts = sa.Table(
    "activity_game_attempts",
    metadata,
    sa.Column(
        "game_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("activity_games.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column("n", sa.Integer, primary_key=True),
    sa.Column("version", sa.Integer, nullable=False),
    sa.Column("turn", sa.Integer, nullable=False),
    sa.Column("seat", sa.Integer, nullable=False),
    sa.Column("proposed", pg.JSONB, nullable=False),
    sa.Column("code", sa.Text, nullable=False),
    sa.Column("set_index", sa.Integer, nullable=True),
    sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
)
