"""Agent seats in Chinese Rummy games.

Spec: docs/tasks/2026-12-28-chinese-rummy-phase4-agent-seats/spec.md ([R30.58]).

``chatroom_agents.plays_games`` is the room creator's switch that seats a bound agent
in a game round of a type that allows agent seats. The subject and producer kind
CHECKs of 0098 gain ``agent``: a seated agent's session and its turn submissions
carry the agent id in ``subject_user_id`` / ``producer_user_id``, which have had no
foreign key since 0098.

FORWARD COMPATIBLE. The column is defaulted false and the CHECKs only widen; code
before 0118 neither reads the column nor writes the new kind.

DOWNGRADE refuses while any agent session or submission exists, since narrowing the
CHECKs would fail on them and deleting a game's seats would corrupt the game. Delete
those rows first. It then drops the column, which clears every room's switch.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0118_game_agent_seats"
down_revision: str = "0117_game_deals_and_attempts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SUBJECT_KIND_CHECK_SQL = "subject_kind IN ('user', 'guest', 'agent')"
PRODUCER_KIND_CHECK_SQL = "producer_kind IN ('user', 'guest', 'agent')"
_OLD_SUBJECT_KIND_CHECK_SQL = "subject_kind IN ('user', 'guest')"
_OLD_PRODUCER_KIND_CHECK_SQL = "producer_kind IN ('user', 'guest')"


def upgrade() -> None:
    op.add_column(
        "chatroom_agents",
        sa.Column("plays_games", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    _replace_check("activity_sessions", "ck_activity_sessions_subject_kind", SUBJECT_KIND_CHECK_SQL)
    _replace_check("activity_submissions", "ck_activity_submissions_producer_kind", PRODUCER_KIND_CHECK_SQL)


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM activity_sessions WHERE subject_kind = 'agent')
               OR EXISTS (SELECT 1 FROM activity_submissions WHERE producer_kind = 'agent') THEN
                RAISE EXCEPTION 'agent game seats exist; delete them before downgrading 0118';
            END IF;
        END $$;
        """
    )
    _replace_check("activity_submissions", "ck_activity_submissions_producer_kind", _OLD_PRODUCER_KIND_CHECK_SQL)
    _replace_check("activity_sessions", "ck_activity_sessions_subject_kind", _OLD_SUBJECT_KIND_CHECK_SQL)
    op.drop_column("chatroom_agents", "plays_games")


def _replace_check(table: str, name: str, predicate: str) -> None:
    # NOT VALID then VALIDATE: the scan of existing rows runs under SHARE UPDATE
    # EXCLUSIVE, so the table stays writable while it does.
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({predicate}) NOT VALID")
    op.execute(f"ALTER TABLE {table} VALIDATE CONSTRAINT {name}")
