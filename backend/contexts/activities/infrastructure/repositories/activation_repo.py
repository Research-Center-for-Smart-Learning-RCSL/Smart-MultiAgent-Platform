"""Persistence for the room-level activity activation invariant."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from contexts.activities.domain.models import ActivationStatus, ActivityActivation
from contexts.activities.infrastructure import tables as t
from shared_kernel.auth.clients import now
from shared_kernel.db.rowcount import rowcount

_ACTIVATION_COLS = (
    t.activity_activations.c.id,
    t.activity_activations.c.chatroom_id,
    t.activity_activations.c.activity_type_id,
    t.activity_activations.c.started_by_user_id,
    t.activity_activations.c.status,
    t.activity_activations.c.created_at,
    t.activity_activations.c.ended_at,
    t.activity_activations.c.started_by_agent_id,
    t.activity_activations.c.time_limit_minutes,
    t.activity_activations.c.deadline_at,
    t.activity_activations.c.completion_notified_at,
    t.activity_activations.c.brief,
)


def _row_to_activation(row: object) -> ActivityActivation:
    return ActivityActivation(
        id=row.id,  # type: ignore[attr-defined]
        chatroom_id=row.chatroom_id,  # type: ignore[attr-defined]
        activity_type_id=row.activity_type_id,  # type: ignore[attr-defined]
        started_by_user_id=row.started_by_user_id,  # type: ignore[attr-defined]
        status=ActivationStatus(row.status),  # type: ignore[attr-defined]
        created_at=row.created_at,  # type: ignore[attr-defined]
        ended_at=row.ended_at,  # type: ignore[attr-defined]
        started_by_agent_id=row.started_by_agent_id,  # type: ignore[attr-defined]
        time_limit_minutes=row.time_limit_minutes,  # type: ignore[attr-defined]
        deadline_at=row.deadline_at,  # type: ignore[attr-defined]
        completion_notified_at=row.completion_notified_at,  # type: ignore[attr-defined]
        brief=row.brief,  # type: ignore[attr-defined]
    )


class ActivationRepository:
    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def get(self, activation_id: uuid.UUID) -> ActivityActivation | None:
        row = (
            await self._db.execute(
                sa.select(*_ACTIVATION_COLS).where(t.activity_activations.c.id == activation_id)
            )
        ).first()
        return _row_to_activation(row) if row is not None else None

    async def get_active(self, chatroom_id: uuid.UUID) -> ActivityActivation | None:
        return await self._get_active(chatroom_id)

    async def current_for_rooms(
        self, chatroom_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, ActivityActivation]:
        """Return the active activation, else latest ended activation, per room."""
        if not chatroom_ids:
            return {}
        active_first = sa.case(
            (t.activity_activations.c.status == ActivationStatus.ACTIVE.value, 0),
            else_=1,
        )
        rows = (
            await self._db.execute(
                sa.select(*_ACTIVATION_COLS)
                .where(t.activity_activations.c.chatroom_id.in_(list(chatroom_ids)))
                .distinct(t.activity_activations.c.chatroom_id)
                .order_by(
                    t.activity_activations.c.chatroom_id,
                    active_first,
                    t.activity_activations.c.created_at.desc(),
                    t.activity_activations.c.id.desc(),
                )
            )
        ).all()
        return {row.chatroom_id: _row_to_activation(row) for row in rows}

    async def get_active_for_update(self, chatroom_id: uuid.UUID) -> ActivityActivation | None:
        """Lock the active row until the caller commits, serializing end with submit."""
        return await self._get_active(chatroom_id, for_update=True)

    async def _get_active(
        self, chatroom_id: uuid.UUID, *, for_update: bool = False
    ) -> ActivityActivation | None:
        statement = sa.select(*_ACTIVATION_COLS).where(
            sa.and_(
                t.activity_activations.c.chatroom_id == chatroom_id,
                t.activity_activations.c.status == ActivationStatus.ACTIVE.value,
            )
        )
        if for_update:
            statement = statement.with_for_update()
        row = (await self._db.execute(statement)).first()
        return _row_to_activation(row) if row is not None else None

    async def create_active(
        self,
        *,
        chatroom_id: uuid.UUID,
        activity_type_id: uuid.UUID,
        started_by_user_id: uuid.UUID,
        started_by_agent_id: uuid.UUID | None = None,
        time_limit_minutes: int | None = None,
        brief: str | None = None,
    ) -> uuid.UUID | None:
        # The deadline is computed in SQL from the same now() that fills
        # created_at, so the two cannot disagree by the round trip.
        deadline = (
            sa.func.now() + sa.func.make_interval(0, 0, 0, 0, 0, sa.literal(time_limit_minutes, sa.Integer))
            if time_limit_minutes is not None
            else None
        )
        result = await self._db.execute(
            pg_insert(t.activity_activations)
            .values(
                chatroom_id=chatroom_id,
                activity_type_id=activity_type_id,
                started_by_user_id=started_by_user_id,
                started_by_agent_id=started_by_agent_id,
                status=ActivationStatus.ACTIVE.value,
                time_limit_minutes=time_limit_minutes,
                deadline_at=deadline,
                brief=brief,
            )
            .on_conflict_do_nothing()
            .returning(t.activity_activations.c.id)
        )
        row = result.first()
        return row.id if row is not None else None

    async def list_active_for_type(self, activity_type_id: uuid.UUID) -> Sequence[ActivityActivation]:
        """Every ACTIVE activation referencing a type, across the project's rooms.
        Used by type deletion's cascade-end (a type is project-scoped, so the id
        alone bounds the set to one project)."""
        rows = (
            await self._db.execute(
                sa.select(*_ACTIVATION_COLS).where(
                    sa.and_(
                        t.activity_activations.c.activity_type_id == activity_type_id,
                        t.activity_activations.c.status == ActivationStatus.ACTIVE.value,
                    )
                )
            )
        ).all()
        return [_row_to_activation(r) for r in rows]

    async def list_all_active(
        self, *, cursor: uuid.UUID | None = None, limit: int = 50
    ) -> Sequence[ActivityActivation]:
        """Every ACTIVE activation across every room, newest first ([R30.31]).

        Unscoped by design and reachable only from the admin surface. Keyset
        pagination on ``(created_at, id)``, matching ``ActivityTypeRepository.list_all``.
        """
        stmt = sa.select(*_ACTIVATION_COLS).where(
            t.activity_activations.c.status == ActivationStatus.ACTIVE.value
        )
        if cursor is not None:
            anchor = (
                sa.select(t.activity_activations.c.created_at)
                .where(t.activity_activations.c.id == cursor)
                .scalar_subquery()
            )
            stmt = stmt.where(
                sa.or_(
                    t.activity_activations.c.created_at < anchor,
                    sa.and_(
                        t.activity_activations.c.created_at == anchor,
                        t.activity_activations.c.id < cursor,
                    ),
                )
            )
        stmt = stmt.order_by(
            t.activity_activations.c.created_at.desc(), t.activity_activations.c.id.desc()
        ).limit(limit)
        rows = (await self._db.execute(stmt)).all()
        return [_row_to_activation(r) for r in rows]

    async def end(self, activation_id: uuid.UUID) -> bool:
        result = await self._db.execute(
            t.activity_activations.update()
            .where(
                sa.and_(
                    t.activity_activations.c.id == activation_id,
                    t.activity_activations.c.status == ActivationStatus.ACTIVE.value,
                )
            )
            .values(status=ActivationStatus.ENDED.value, ended_at=now())
        )
        return bool(rowcount(result))

    async def claim_due_deadlines(self, *, limit: int = 100) -> list[ActivityActivation]:
        """Claim every active round whose deadline has passed and is unclaimed ([R15.28]).

        The guarded UPDATE is the once-claim: of two concurrent sweeps, only one
        sees a row with ``deadline_notified_at IS NULL``. A round ended before its
        deadline is never returned, because the status guard excludes it.
        """
        due = (
            sa.select(t.activity_activations.c.id)
            .where(
                sa.and_(
                    t.activity_activations.c.status == ActivationStatus.ACTIVE.value,
                    t.activity_activations.c.deadline_at.is_not(None),
                    t.activity_activations.c.deadline_at <= sa.func.now(),
                    t.activity_activations.c.deadline_notified_at.is_(None),
                )
            )
            .order_by(t.activity_activations.c.deadline_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
            .scalar_subquery()
        )
        rows = (
            await self._db.execute(
                t.activity_activations.update()
                .where(
                    sa.and_(
                        t.activity_activations.c.id.in_(due),
                        t.activity_activations.c.deadline_notified_at.is_(None),
                    )
                )
                .values(deadline_notified_at=sa.func.now())
                .returning(*_ACTIVATION_COLS)
            )
        ).all()
        return [_row_to_activation(r) for r in rows]

    async def claim_completion(self, activation_id: uuid.UUID) -> bool:
        """Claim the one all-submitted wake of an active round, or for a game round its
        one game-end wake ([R15.28])."""
        result = await self._db.execute(
            t.activity_activations.update()
            .where(
                sa.and_(
                    t.activity_activations.c.id == activation_id,
                    t.activity_activations.c.status == ActivationStatus.ACTIVE.value,
                    t.activity_activations.c.completion_notified_at.is_(None),
                )
            )
            .values(completion_notified_at=sa.func.now())
        )
        return bool(rowcount(result))


__all__ = ["ActivationRepository"]
