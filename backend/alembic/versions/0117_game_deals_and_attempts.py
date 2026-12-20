"""Fixed deals, penalty draws and refused plays for Chinese Rummy.

Spec: docs/tasks/2026-12-20-chinese-rummy-phase2-rules-and-board/spec.md
([R30.51], [R30.53], [R30.57]).

``activity_games.deal_set`` and ``deal`` name the fixed deal a game was dealt from,
null for a game dealt at random. ``activity_game_moves.penalty`` marks the draw that
ends a turn whose play broke a rule of the game. ``activity_game_attempts`` is the
append-only record of those refused plays: the proposed sets as tile ids, the rule
broken and the set it was found in.

FORWARD COMPATIBLE. The new columns are nullable or defaulted and the table is
new; code before 0117 neither reads nor writes them.

DOWNGRADE drops the table and the three columns, which discards the deal names,
the penalty marks and every recorded refused play.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

from alembic import op

revision: str = "0117_game_deals_and_attempts"
down_revision: str = "0116_activity_games"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("activity_games", sa.Column("deal_set", sa.Text, nullable=True))
    op.add_column("activity_games", sa.Column("deal", sa.Text, nullable=True))
    op.create_check_constraint(
        "ck_activity_games_deal_pair", "activity_games", "(deal_set IS NULL) = (deal IS NULL)"
    )
    op.add_column(
        "activity_game_moves",
        sa.Column("penalty", sa.Boolean, nullable=False, server_default=sa.text("false")),
    )
    op.create_table(
        "activity_game_attempts",
        sa.Column(
            "game_id",
            pg.UUID(as_uuid=True),
            sa.ForeignKey("activity_games.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        # Order of the refusal within the game, from 1.
        sa.Column("n", sa.Integer, primary_key=True),
        # The game version the play was proposed against.
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("turn", sa.Integer, nullable=False),
        sa.Column("seat", sa.Integer, nullable=False),
        # The whole proposed table as tile ids, which holds only tiles already on the
        # table or that the player chose to place from their rack.
        sa.Column("proposed", pg.JSONB, nullable=False),
        sa.Column("code", sa.Text, nullable=False),
        sa.Column("set_index", sa.Integer, nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
    )


def downgrade() -> None:
    op.drop_table("activity_game_attempts")
    op.drop_column("activity_game_moves", "penalty")
    op.drop_constraint("ck_activity_games_deal_pair", "activity_games", type_="check")
    op.drop_column("activity_games", "deal")
    op.drop_column("activity_games", "deal_set")
