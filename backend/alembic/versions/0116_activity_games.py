"""Game activity types and the state of a Chinese Rummy game.

Spec: docs/tasks/2026-12-14-chinese-rummy-activity/spec.md, milestone 2
([R30.50], [R30.51], [R30.52], [R30.53]).

``game_config`` marks an activity type as a game and states its rules. It is a
behavioural definition field like ``group_config``, so the revision table gains it
too. ``activity_games`` holds one game per activation: the whole table, the draw
pile and the turn pointer, all server-authoritative. ``activity_game_hands`` pins
the roster, one private rack per session. ``activity_game_moves`` is the append-only
public log of committed turns.

FORWARD COMPATIBLE. The two new columns are nullable and nothing pre-0116 reads
them; the tables are new. Old code runs on this schema unchanged.

DOWNGRADE drops the three tables and both columns, which discards every game
played; the submissions that recorded each turn are kept.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

from alembic import op

revision: str = "0116_activity_games"
down_revision: str = "0115_room_group_proposals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_STATUS_CHECK = "ck_activity_games_status"
_END_CHECK = "ck_activity_games_end_reason"
_KIND_CHECK = "ck_activity_game_moves_kind"


def upgrade() -> None:
    op.add_column("activity_types", sa.Column("game_config", pg.JSONB, nullable=True))
    op.add_column("activity_type_revisions", sa.Column("game_config", pg.JSONB, nullable=True))

    op.create_table(
        "activity_games",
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
        # The game_config and lexicon version the game was played under, so a later
        # edit of the type cannot change what an export says about this game.
        sa.Column("config", pg.JSONB, nullable=False),
        sa.Column("lexicon_version", sa.Text, nullable=False),
        sa.Column("seed", sa.BigInteger, nullable=False),
        # Face value of every tile, indexed by tile id. Server-only: a read model
        # must resolve only the tiles on the table through it.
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
        sa.CheckConstraint("status IN ('active', 'finished')", name=_STATUS_CHECK),
        sa.CheckConstraint(
            "end_reason IS NULL OR end_reason IN ('all_racks_empty', 'stalled', 'time_up', 'ended')",
            name=_END_CHECK,
        ),
        sa.CheckConstraint(
            "(status = 'active') = (end_reason IS NULL)",
            name="ck_activity_games_status_end_reason",
        ),
    )

    op.create_table(
        "activity_game_hands",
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
        # The rack: sorted tile ids. Readable only by the session's own subject.
        sa.Column("tiles", pg.JSONB, nullable=False),
        sa.UniqueConstraint("game_id", "session_id", name="uq_activity_game_hands_session"),
    )

    op.create_table(
        "activity_game_moves",
        sa.Column(
            "game_id",
            pg.UUID(as_uuid=True),
            sa.ForeignKey("activity_games.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        # The game version after the move, which orders the log.
        sa.Column("n", sa.Integer, primary_key=True),
        sa.Column("seat", sa.Integer, nullable=False),
        sa.Column("turn", sa.Integer, nullable=False),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("automatic", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("added", pg.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("removed", pg.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("placed", sa.Integer, nullable=False, server_default=sa.text("0")),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("kind IN ('play', 'draw', 'pass')", name=_KIND_CHECK),
    )


def downgrade() -> None:
    op.drop_table("activity_game_moves")
    op.drop_table("activity_game_hands")
    op.drop_table("activity_games")
    op.drop_column("activity_type_revisions", "game_config")
    op.drop_column("activity_types", "game_config")
