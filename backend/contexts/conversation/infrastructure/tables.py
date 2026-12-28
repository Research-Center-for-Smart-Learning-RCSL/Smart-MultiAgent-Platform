"""SQLAlchemy Core tables for the conversation context."""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

from contexts.conversation.domain.models import ChatroomAgentBubbleColor
from shared_kernel.db import metadata

workspaces = sa.Table(
    "workspaces",
    metadata,
    sa.Column("id", pg.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
    sa.Column(
        "project_id", pg.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    ),
    sa.Column("name", sa.Text, nullable=False),
    # Phase 2b WS3 (R11.10/R11.17, migration 0046): strict-by-default privacy
    # opt-in for a workspace-owned Concept Map — disabled until a Project Owner
    # enables it. Bool NOT NULL, matching the migration server_default false.
    sa.Column(
        "concept_map_enabled",
        sa.Boolean,
        nullable=False,
        server_default=sa.text("false"),
    ),
    sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
    sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
)

chatrooms = sa.Table(
    "chatrooms",
    metadata,
    sa.Column("id", pg.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
    sa.Column(
        "workspace_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("name", sa.Text, nullable=False),
    sa.Column("allow_org_members", sa.Boolean, nullable=False, server_default=sa.text("false")),
    sa.Column("allow_project_members", sa.Boolean, nullable=False, server_default=sa.text("true")),
    sa.Column("allow_project_owners_only", sa.Boolean, nullable=False, server_default=sa.text("false")),
    sa.Column("allow_guest_links", sa.Boolean, nullable=False, server_default=sa.text("false")),
    # §13.2a tier. Independent of the binding rows: a bound room whose flag is off
    # grants nothing, and the flag on with nothing bound admits nobody (R13.29).
    sa.Column("allow_member_groups", sa.Boolean, nullable=False, server_default=sa.text("false")),
    sa.Column("guest_token", sa.Text, nullable=False, unique=True),
    sa.Column("version", sa.Integer, nullable=False, server_default=sa.text("1")),
    sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
    sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
    sa.Column(
        "created_by_user_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    ),
    sa.Column("disclose_observers", sa.Boolean, nullable=False, server_default=sa.text("true")),
    # §32 ([R32.05], migration 0082). Defaults true like `disclose_observers` and
    # unlike every access flag above: the failure mode of disclosing with no reader
    # is a redundant chip, and of the opposite is unsent text read with nothing on
    # screen to say so.
    sa.Column("disclose_drafts", sa.Boolean, nullable=False, server_default=sa.text("true")),
    # Class start ([R15.27], migration 0106). NULL config means off. The two
    # timestamps belong to the current class; a creator reset clears both.
    sa.Column("class_start_config", pg.JSONB, nullable=True),
    sa.Column("class_first_arrival_at", sa.TIMESTAMP(timezone=True), nullable=True),
    sa.Column("class_started_at", sa.TIMESTAMP(timezone=True), nullable=True),
    # Class close ([R15.30], migration 0107). Belongs to the current class like the
    # two above; the creator reset and reopen clear it.
    sa.Column("class_closed_at", sa.TIMESTAMP(timezone=True), nullable=True),
)

chatroom_agents = sa.Table(
    "chatroom_agents",
    metadata,
    sa.Column(
        "chatroom_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("chatrooms.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column(
        "agent_id", pg.UUID(as_uuid=True), sa.ForeignKey("agents.id", ondelete="CASCADE"), primary_key=True
    ),
    # PG ENUM created in migration 0041 — must match the DB type, not sa.Text
    # (see the sender_type comment below for the asyncpg constraint).
    sa.Column(
        "role",
        pg.ENUM("normal", "observer", name="chatroom_agent_role", create_type=False),
        nullable=False,
        server_default=sa.text("'normal'::chatroom_agent_role"),
    ),
    sa.Column(
        "bubble_color",
        pg.ENUM(
            *(c.value for c in ChatroomAgentBubbleColor),
            name="chatroom_agent_bubble_color",
            create_type=False,
        ),
        nullable=True,
    ),
    # Delegated activity control ([R30.37], migration 0078). Two CHECK constraints
    # in the DB keep a live grant from being empty or unattributable; they are not
    # declared here because SQLAlchemy Core would then try to create them, and the
    # migration owns the schema. `pg.JSONB`/`sa.Boolean` match 0078 exactly, per the
    # ORM/migration type rule above.
    sa.Column(
        "may_control_activities",
        sa.Boolean,
        nullable=False,
        server_default=sa.text("false"),
    ),
    sa.Column(
        "activity_type_allowlist",
        pg.JSONB,
        nullable=False,
        server_default=sa.text("'[]'::jsonb"),
    ),
    # Live draft reading ([R32.03], migration 0082). Shares `granted_by_user_id`
    # with the activity grant above rather than adding a second grantor column:
    # both reads ask the same question ("is anyone answerable for this?") and two
    # columns would admit a state where they disagree. No CHECK, for the reason
    # 0078 records about `ON DELETE SET NULL` and GDPR erasure; the invariant is a
    # read-time one in `ChatroomAgentRepository.draft_read_grant`.
    sa.Column(
        "may_read_drafts",
        sa.Boolean,
        nullable=False,
        server_default=sa.text("false"),
    ),
    sa.Column(
        "may_read_canvas",
        sa.Boolean,
        nullable=False,
        server_default=sa.text("false"),
    ),
    sa.Column(
        "may_write_canvas",
        sa.Boolean,
        nullable=False,
        server_default=sa.text("false"),
    ),
    sa.Column(
        "granted_by_user_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    ),
    # Room-owned wake-up layers ([R15.09], migration 0104). `binding_id` is fresh
    # per bind and per role change, so either is a new incarnation that inherits
    # nothing; the two
    # layers are sparse and parsed by `orchestration.domain.room_wakeup`.
    sa.Column(
        "binding_id", pg.UUID(as_uuid=True), nullable=False, server_default=sa.text("gen_random_uuid()")
    ),
    sa.Column("wakeup_version", sa.Integer, nullable=False, server_default=sa.text("1")),
    sa.Column("wakeup_room_overrides", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column("wakeup_runtime_overrides", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column("wakeup_runtime_started_at", sa.DateTime(timezone=True), nullable=True),
    # [R30.58], migration 0118. The room creator's switch seating this agent in game
    # rounds of a type that allows agent seats. Not a grant to act for a person, so
    # it carries no grantor; an observer binding never plays (checked at write and
    # again when a round reads the players).
    sa.Column(
        "plays_games",
        sa.Boolean,
        nullable=False,
        server_default=sa.text("false"),
    ),
    # [R34.01], migration 0110. Its CHECK against `role` and the one-teacher index
    # are owned by the migration, like the 0078 grant CHECKs.
    sa.Column(
        "classroom_role",
        pg.ENUM("none", "teacher", "peer", "analyst", name="classroom_agent_role", create_type=False),
        nullable=False,
        server_default=sa.text("'none'::classroom_agent_role"),
    ),
)

agent_observations = sa.Table(
    "agent_observations",
    metadata,
    sa.Column("id", pg.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
    sa.Column(
        "chatroom_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("chatrooms.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column(
        "agent_id", pg.UUID(as_uuid=True), sa.ForeignKey("agents.id", ondelete="CASCADE"), nullable=False
    ),
    sa.Column("content_md", sa.Text, nullable=False),
    sa.Column("metadata", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
    # [R28.15] — the ordered presentation blocks, separate from `metadata` on
    # purpose: that column holds engine telemetry, and mixing agent-chosen content
    # into it makes every future reader guess which keys are which.
    sa.Column("blocks", pg.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
    sa.Column("trigger", sa.Text, nullable=False),
    sa.Column("trigger_message_id", pg.UUID(as_uuid=True), nullable=True),
    sa.Column("released_at", sa.TIMESTAMP(timezone=True), nullable=True),
    sa.Column("release_target", pg.JSONB, nullable=True),
    sa.Column(
        "released_by_user_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    ),
    sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
    sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
    # [R34.02], migration 0110.
    sa.Column("is_alert", sa.Boolean, nullable=False, server_default=sa.text("false")),
    sa.Column("alert_reason", sa.Text, nullable=True),
    sa.Column("first_viewed_at", sa.TIMESTAMP(timezone=True), nullable=True),
    sa.Column("first_viewed_via", sa.Text, nullable=True),
    sa.Column("first_action_at", sa.TIMESTAMP(timezone=True), nullable=True),
    sa.Column("first_action_kind", sa.Text, nullable=True),
)

# [R34.04], [R34.05], migration 0111.
analyst_notices = sa.Table(
    "analyst_notices",
    metadata,
    sa.Column("id", pg.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
    sa.Column(
        "chatroom_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("chatrooms.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column(
        "analyst_agent_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("agents.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("analyst_binding_id", pg.UUID(as_uuid=True), nullable=False),
    sa.Column(
        "teacher_agent_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("agents.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("teacher_binding_id", pg.UUID(as_uuid=True), nullable=False),
    sa.Column("error_kind", sa.Text, nullable=False),
    sa.Column("error", sa.Text, nullable=False),
    sa.Column("suggestion", sa.Text, nullable=False),
    sa.Column(
        "about_message_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("messages.id", ondelete="SET NULL"),
        nullable=True,
    ),
    sa.Column("decision", sa.Text, nullable=True),
    sa.Column("reason", sa.Text, nullable=True),
    sa.Column("responded_at", sa.TIMESTAMP(timezone=True), nullable=True),
    sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
)

# [R34.06]; 0112. Constraints live in the migration.
peer_reply_reviews = sa.Table(
    "peer_reply_reviews",
    metadata,
    sa.Column("id", pg.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
    sa.Column(
        "chatroom_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("chatrooms.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column(
        "peer_agent_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("agents.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("peer_binding_id", pg.UUID(as_uuid=True), nullable=False),
    sa.Column(
        "teacher_agent_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("agents.id", ondelete="CASCADE"),
        nullable=True,
    ),
    sa.Column("teacher_binding_id", pg.UUID(as_uuid=True), nullable=True),
    sa.Column("draft", sa.Text, nullable=False),
    sa.Column("reply_metadata", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column(
        "trigger_message_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("messages.id", ondelete="SET NULL"),
        nullable=True,
    ),
    sa.Column("status", sa.Text, nullable=False, server_default=sa.text("'pending'")),
    sa.Column("attempt", sa.Integer, nullable=False, server_default=sa.text("1")),
    sa.Column("due_at", sa.TIMESTAMP(timezone=True), nullable=False),
    sa.Column("reason", sa.Text, nullable=True),
    sa.Column("revised_text", sa.Text, nullable=True),
    sa.Column("expire_reason", sa.Text, nullable=True),
    sa.Column("decided_at", sa.TIMESTAMP(timezone=True), nullable=True),
    sa.Column(
        "posted_message_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("messages.id", ondelete="SET NULL"),
        nullable=True,
    ),
    sa.Column("peer_told_at", sa.TIMESTAMP(timezone=True), nullable=True),
    sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
)

chatroom_guests = sa.Table(
    "chatroom_guests",
    metadata,
    sa.Column(
        "chatroom_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("chatrooms.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column(
        "user_id", pg.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    ),
    sa.Column("joined_via_token", sa.Text, nullable=False),
    sa.Column("display_name", sa.String(100), nullable=True),
    sa.Column("joined_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
)

chatroom_member_groups = sa.Table(
    "chatroom_member_groups",
    metadata,
    sa.Column(
        "chatroom_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("chatrooms.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column(
        "member_group_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("member_groups.id", ondelete="CASCADE"),
        primary_key=True,
    ),
)

guest_sessions = sa.Table(
    "guest_sessions",
    metadata,
    sa.Column("id", pg.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
    sa.Column(
        "chatroom_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("chatrooms.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("display_name", sa.String(100), nullable=False),
    sa.Column("browser_id", sa.Text, nullable=True),
    sa.Column("refresh_token_hash", sa.Text, nullable=False, unique=True),
    sa.Column("last_seen_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
    sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
    sa.Column("revoked_at", sa.TIMESTAMP(timezone=True), nullable=True),
)

# No FK on guest_session_id: a ban must outlive the session purge (0099).
chatroom_guest_bans = sa.Table(
    "chatroom_guest_bans",
    metadata,
    sa.Column("id", pg.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
    sa.Column(
        "chatroom_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("chatrooms.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("guest_session_id", pg.UUID(as_uuid=True), nullable=False),
    sa.Column("browser_id_hash", sa.Text, nullable=True),
    sa.Column("display_name", sa.String(100), nullable=False),
    sa.Column(
        "created_by", pg.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    ),
    sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
    sa.UniqueConstraint("chatroom_id", "guest_session_id", name="uq_chatroom_guest_bans_room_session"),
)

messages = sa.Table(
    "messages",
    metadata,
    sa.Column("id", pg.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
    sa.Column(
        "chatroom_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("chatrooms.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column(
        # Must match the DB type created in migration 0017 (PG ENUM
        # `message_sender_type`), not sa.Text — asyncpg refuses to bind a
        # VARCHAR parameter into an enum column (DatatypeMismatchError).
        # "guest" added by migration 0085.
        "sender_type",
        pg.ENUM("user", "agent", "system", "guest", name="message_sender_type", create_type=False),
        nullable=False,
    ),
    sa.Column("sender_id", pg.UUID(as_uuid=True), nullable=True),
    sa.Column("content_md", sa.Text, nullable=False, server_default=sa.text("''")),
    sa.Column("content_tsv", pg.TSVECTOR, nullable=True),
    sa.Column("metadata", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column("version", sa.Integer, nullable=False, server_default=sa.text("1")),
    # Insert time, not transaction start (migration 0102): clients page new
    # messages by `created_at`, and an agent reply's transaction opens when its
    # stream begins.
    sa.Column(
        "created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("clock_timestamp()")
    ),
    sa.Column("edited_at", sa.TIMESTAMP(timezone=True), nullable=True),
    sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
)

message_edits = sa.Table(
    "message_edits",
    metadata,
    sa.Column("id", pg.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
    sa.Column(
        "message_id", pg.UUID(as_uuid=True), sa.ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
    ),
    sa.Column("old_content_md", sa.Text, nullable=False),
    sa.Column(
        "edited_by_user_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    ),
    sa.Column("edited_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
)

message_attachments = sa.Table(
    "message_attachments",
    metadata,
    sa.Column("id", pg.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
    sa.Column(
        "message_id", pg.UUID(as_uuid=True), sa.ForeignKey("messages.id", ondelete="CASCADE"), nullable=True
    ),
    sa.Column("filename", sa.Text, nullable=False),
    sa.Column("mime", sa.Text, nullable=False),
    sa.Column("size_bytes", sa.BigInteger, nullable=False),
    sa.Column("minio_path", sa.Text, nullable=False),
    # PG ENUMs created in migration 0017 — must match the DB type, not sa.Text,
    # or asyncpg binds a VARCHAR param into the enum column and every WHERE/SET
    # on these columns fails (operator does not exist: <enum> = character varying).
    # Same fix as sender_type above.
    sa.Column(
        "status",
        pg.ENUM("active", "quarantined", "expired", name="message_attachment_status", create_type=False),
        nullable=False,
        server_default=sa.text("'active'::message_attachment_status"),
    ),
    sa.Column(
        "scan_status",
        pg.ENUM("pending", "clean", "quarantined", "skipped", name="message_scan_status", create_type=False),
        nullable=False,
        server_default=sa.text("'pending'::message_scan_status"),
    ),
    sa.Column("scan_at", sa.TIMESTAMP(timezone=True), nullable=True),
    sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=True),
    sa.Column(
        "chatroom_id", pg.UUID(as_uuid=True), sa.ForeignKey("chatrooms.id", ondelete="CASCADE"), nullable=True
    ),
    # A users.id or, for an anonymous guest, a guest_sessions.id -- no
    # ForeignKey since 0098. NULL means an agent artifact, which is why a guest
    # upload is never stored as NULL; the bound message's sender_type tells a
    # guest uploader from a user.
    sa.Column("uploaded_by_user_id", pg.UUID(as_uuid=True), nullable=True),
    sa.Column("extracted_text", sa.Text, nullable=True),
    # PG ENUM created in migration 0040 — must match the DB type, not sa.Text
    # (see the sender_type/status comments above for the asyncpg constraint).
    sa.Column(
        "extraction_status",
        pg.ENUM(
            "pending",
            "extracted",
            "empty",
            "unsupported",
            "failed",
            name="message_attachment_extraction_status",
            create_type=False,
        ),
        nullable=False,
        server_default=sa.text("'pending'::message_attachment_extraction_status"),
    ),
    sa.Column("extracted_at", sa.TIMESTAMP(timezone=True), nullable=True),
)


__all__ = [
    "agent_observations",
    "analyst_notices",
    "chatroom_agents",
    "chatroom_guests",
    "chatroom_member_groups",
    "chatrooms",
    "message_attachments",
    "message_edits",
    "messages",
    "peer_reply_reviews",
    "workspaces",
]
