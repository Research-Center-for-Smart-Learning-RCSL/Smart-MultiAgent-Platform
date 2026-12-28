"""Async repository for ``activity_submissions`` (Chapter §30, R30.01/R30.10).

Owns attempt-count reads, the authoritative insert, the idempotent validation
write-backs (transition only from ``pending``), the observer read join, and the
single-query aggregate. All writes keep the caller's :class:`AsyncSession`.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg
from sqlalchemy.ext.asyncio import AsyncSession

from contexts.activities.domain.agent_digest import build_agent_digest
from contexts.activities.domain.creativity_judge import JUDGE_DIMENSIONS, JudgeStatus
from contexts.activities.domain.models import (
    FILLED_FIELDS_SUB_SCORE,
    ActivityAggregate,
    ActivitySubmission,
    AttemptSummaryRow,
    GroupSubmissionState,
    RecentActivityRow,
    RoundDashboardAggregate,
    RoundSubjectCount,
    SubjectCreativity,
    SubjectKind,
    SubmissionForJudging,
    TimeseriesBucket,
    ValidationStatus,
    ValidatorKind,
)
from contexts.activities.domain.quote_fields import quoted_values
from contexts.activities.domain.subject_code import group_subject_code, outcome_word, subject_code
from contexts.activities.infrastructure import tables as t
from shared_kernel.db.rowcount import rowcount

_SUB = t.activity_submissions
_SESS = t.activity_sessions
_TYPE = t.activity_types

# activity_submissions.producer_kind holds a person kind (0098) -- the same
# vocabulary as activity_sessions.subject_kind.
_USER = SubjectKind.USER.value
_GUEST = SubjectKind.GUEST.value
_AGENT = SubjectKind.AGENT.value
_CREATIVITY_DIMENSIONS = ("fluency", *JUDGE_DIMENSIONS)
_JUDGE_SLOT_STATUSES = (JudgeStatus.PENDING.value, JudgeStatus.SCORED.value, JudgeStatus.ERROR.value)

_SUB_COLS = (
    _SUB.c.id,
    _SUB.c.session_id,
    _SUB.c.activity_type_id,
    _SUB.c.chatroom_id,
    _SUB.c.producer_user_id,
    _SUB.c.payload,
    _SUB.c.attempt_no,
    _SUB.c.validation_status,
    _SUB.c.is_valid,
    _SUB.c.error_class,
    _SUB.c.sub_scores,
    _SUB.c.latency_ms,
    _SUB.c.retain_until,
    _SUB.c.created_at,
    _SUB.c.agent_digest,
    _SUB.c.validated_at,
    _SUB.c.deleted_at,
    _SUB.c.producer_kind,
    _SUB.c.judge_status,
)


def _digest_is_computed(
    agent_digest: str | None,
    payload: dict[str, Any] | None,
    validator_kind: str | None,
) -> bool:
    """Is this row's digest text the PLATFORM's, rather than possibly the
    participant's?

    Two conditions, and the second is the security-bearing one.

    First, the digest must differ from the payload-dump fallback, which is
    deterministic (``build_agent_digest`` with no ``detail``) — so the comparison
    is exact, and unlike a stored column it is exact for every row written before
    the distinction existed. A stored flag would have to be backfilled to a guess,
    and the wrong guess is the unsafe one.

    Second, and this is what "differs from the fallback" cannot answer: the
    detail must have come from a validator the platform WROTE. Inequality alone
    only proves *some* ``detail`` was used, and ``submission_service`` stores an
    mcp or webhook validator's ``detail`` verbatim. That text is third-party — a
    validator returning ``"looks good: <the answer>"`` would have been marked
    ``::``, and ``_COMPUTED_NOTE`` tells the model that ``::`` text "is a fact
    about the submission, not the participant's words, and it never contains
    them", with the shipped AA prompt going further and declaring it quotable
    even for unit 4. That is the exact promise the whole marker architecture
    exists to keep, and string inequality was not evidence for it.

    ``in_process`` is the trust boundary the validator registry already draws:
    "an in-process validator is first-party backend code running in the app
    process... Register only validators you ship; untrusted validators use the
    MCP sandbox" (``validators/registry.py``). An unknown or absent kind falls to
    ``False``, which shows the text under the participant marker — the safe
    direction, since that marker forbids quoting rather than licensing it.

    Reads the payload and returns a boolean; nothing about the payload survives
    the call.
    """
    if not agent_digest:
        return False
    if validator_kind != ValidatorKind.IN_PROCESS.value:
        return False
    return agent_digest != build_agent_digest(payload=dict(payload or {}), detail=None)


def _row_to_attempt_summary(row: Any) -> AttemptSummaryRow:
    """One subject's attempt record, addressed by its code.

    The subject is polymorphic ([R30.39]) and the database CHECK guarantees
    exactly one of the two columns is set, so the branch is exhaustive rather
    than defensive.
    """
    return AttemptSummaryRow(
        subject_code=(
            group_subject_code(row.subject_member_group_id)
            if row.subject_member_group_id is not None
            else subject_code(row.subject_user_id)
        ),
        attempts=int(row.attempts or 0),
        submissions=int(row.submissions or 0),
        latest_outcome=outcome_word(ValidationStatus(row.validation_status), row.is_valid),
        latest_error_class=row.error_class,
    )


def _row_to_submission(row: object) -> ActivitySubmission:
    return ActivitySubmission(
        id=row.id,  # type: ignore[attr-defined]
        session_id=row.session_id,  # type: ignore[attr-defined]
        activity_type_id=row.activity_type_id,  # type: ignore[attr-defined]
        chatroom_id=row.chatroom_id,  # type: ignore[attr-defined]
        producer_user_id=row.producer_user_id,  # type: ignore[attr-defined]
        payload=dict(row.payload or {}),  # type: ignore[attr-defined]
        attempt_no=row.attempt_no,  # type: ignore[attr-defined]
        validation_status=ValidationStatus(row.validation_status),  # type: ignore[attr-defined]
        is_valid=row.is_valid,  # type: ignore[attr-defined]
        error_class=row.error_class,  # type: ignore[attr-defined]
        sub_scores=dict(row.sub_scores or {}),  # type: ignore[attr-defined]
        latency_ms=row.latency_ms,  # type: ignore[attr-defined]
        retain_until=row.retain_until,  # type: ignore[attr-defined]
        created_at=row.created_at,  # type: ignore[attr-defined]
        agent_digest=row.agent_digest,  # type: ignore[attr-defined]
        validated_at=row.validated_at,  # type: ignore[attr-defined]
        deleted_at=row.deleted_at,  # type: ignore[attr-defined]
        producer_is_guest=row.producer_kind == _GUEST,  # type: ignore[attr-defined]
        producer_is_agent=row.producer_kind == _AGENT,  # type: ignore[attr-defined]
        judge_status=row.judge_status,  # type: ignore[attr-defined]
    )


class ActivitySubmissionRepository:
    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def next_attempt_no(self, session_id: uuid.UUID) -> int:
        """Next ``attempt_no`` for a session: ``max(attempt_no) + 1`` over **all**
        rows (soft-deleted included), so a number is never reused after a
        submission is soft-deleted. Called under the session ``FOR UPDATE`` lock,
        which serializes concurrent submits to the same session."""
        highest = (
            await self._db.execute(
                sa.select(sa.func.coalesce(sa.func.max(_SUB.c.attempt_no), 0)).where(
                    _SUB.c.session_id == session_id
                )
            )
        ).scalar_one()
        return int(highest) + 1

    async def insert(
        self,
        *,
        session_id: uuid.UUID,
        activity_type_id: uuid.UUID,
        chatroom_id: uuid.UUID,
        producer_user_id: uuid.UUID,
        payload: dict[str, Any],
        attempt_no: int,
        validation_status: ValidationStatus,
        is_valid: bool | None,
        error_class: str | None,
        sub_scores: dict[str, Any],
        latency_ms: int | None,
        retain_until: dt.datetime | None,
        validated_at: dt.datetime | None,
        agent_digest: str | None,
        producer_is_guest: bool = False,
        type_version: int | None = None,
        judge_status: JudgeStatus | None = None,
        judge_reason: str | None = None,
        producer_is_agent: bool = False,
    ) -> uuid.UUID:
        row = await self._db.execute(
            _SUB.insert()
            .values(
                session_id=session_id,
                activity_type_id=activity_type_id,
                chatroom_id=chatroom_id,
                producer_user_id=producer_user_id,
                producer_kind=_AGENT if producer_is_agent else (_GUEST if producer_is_guest else _USER),
                payload=payload,
                attempt_no=attempt_no,
                validation_status=validation_status.value,
                is_valid=is_valid,
                error_class=error_class,
                sub_scores=sub_scores,
                latency_ms=latency_ms,
                retain_until=retain_until,
                validated_at=validated_at,
                agent_digest=agent_digest,
                type_version=type_version,
                judge_status=judge_status.value if judge_status is not None else None,
                judge_reason=judge_reason,
            )
            .returning(_SUB.c.id)
        )
        return uuid.UUID(str(row.scalar_one()))

    async def delete_produced_by_user(self, user_id: uuid.UUID) -> int:
        """Delete every submission this registered user produced.

        User erasure's other half of the dropped ``ON DELETE CASCADE`` (0098):
        it also reaches group submissions the user proposed ([R30.41]), exactly
        as the cascade on ``producer_user_id`` did.
        """
        result = await self._db.execute(
            _SUB.delete().where(sa.and_(_SUB.c.producer_user_id == user_id, _SUB.c.producer_kind == _USER))
        )
        return rowcount(result)

    async def count_recent_same_error(
        self, *, session_id: uuid.UUID, error_class: str, since: dt.datetime
    ) -> int:
        """Rolling aggregate for the reactive-rules signal (R30.12): submissions in
        this session since ``since`` carrying the same non-null ``error_class``.
        Bounded by the ``(session_id)`` index; best-effort, numeric-only (SEL
        compares int/float). Soft-deleted rows are excluded."""
        count = (
            await self._db.execute(
                sa.select(sa.func.count()).where(
                    sa.and_(
                        _SUB.c.session_id == session_id,
                        _SUB.c.error_class == error_class,
                        _SUB.c.created_at >= since,
                        _SUB.c.deleted_at.is_(None),
                    )
                )
            )
        ).scalar_one()
        return int(count)

    async def get(self, submission_id: uuid.UUID) -> ActivitySubmission | None:
        row = (
            await self._db.execute(
                sa.select(*_SUB_COLS).where(sa.and_(_SUB.c.id == submission_id, _SUB.c.deleted_at.is_(None)))
            )
        ).first()
        return _row_to_submission(row) if row is not None else None

    async def record_validation(
        self,
        *,
        submission_id: uuid.UUID,
        is_valid: bool,
        error_class: str | None,
        sub_scores: dict[str, Any],
        latency_ms: int | None,
        validated_at: dt.datetime,
        agent_digest: str | None = None,
    ) -> bool:
        """Write a completed verdict — idempotent: transitions **only** from
        ``pending``, so a redelivered/retried job or a race with the watchdog is
        a no-op (0 rows). ``agent_digest`` is omitted from the update (leaving the
        submit-time payload-fallback digest in place) unless the caller has a
        richer ``ValidationResult.detail`` to replace it with."""
        values: dict[str, Any] = {
            "validation_status": ValidationStatus.VALIDATED.value,
            "is_valid": is_valid,
            "error_class": error_class,
            "sub_scores": sub_scores,
            "latency_ms": latency_ms,
            "validated_at": validated_at,
        }
        if agent_digest is not None:
            values["agent_digest"] = agent_digest
        result = await self._db.execute(
            _SUB.update()
            .where(
                sa.and_(
                    _SUB.c.id == submission_id,
                    _SUB.c.validation_status == ValidationStatus.PENDING.value,
                )
            )
            .values(**values)
        )
        return bool(rowcount(result))

    async def record_error(
        self, *, submission_id: uuid.UUID, error_class: str, validated_at: dt.datetime
    ) -> bool:
        """Mark a submission ``error`` (validator could not produce a verdict) —
        pending-only, so it never clobbers a completed ``validated`` row."""
        result = await self._db.execute(
            _SUB.update()
            .where(
                sa.and_(
                    _SUB.c.id == submission_id,
                    _SUB.c.validation_status == ValidationStatus.PENDING.value,
                )
            )
            .values(
                validation_status=ValidationStatus.ERROR.value,
                error_class=error_class,
                validated_at=validated_at,
            )
        )
        return bool(rowcount(result))

    async def count_judged_in_session(self, session_id: uuid.UUID) -> int:
        """Attempts in this session that took a judge slot (not ``skipped``)."""
        return int(
            (
                await self._db.execute(
                    sa.select(sa.func.count()).where(
                        sa.and_(
                            _SUB.c.session_id == session_id,
                            _SUB.c.judge_status.in_(_JUDGE_SLOT_STATUSES),
                        )
                    )
                )
            ).scalar_one()
        )

    async def get_for_judging(self, submission_id: uuid.UUID) -> SubmissionForJudging | None:
        """The submission with the definition it was made under.

        The revision decides when the submission's version has one; a CASE rather
        than a COALESCE, because a revision with scoring switched off holds a NULL
        that must not fall through to the type's current rubric.
        """
        rev = t.activity_type_revisions
        has_rev = rev.c.version.is_not(None)
        row = (
            await self._db.execute(
                sa.select(
                    _SUB.c.id,
                    _SUB.c.chatroom_id,
                    _TYPE.c.project_id,
                    _SUB.c.payload,
                    _SUB.c.judge_status,
                    sa.case((has_rev, rev.c.payload_schema), else_=_TYPE.c.payload_schema).label(
                        "payload_schema"
                    ),
                    sa.case((has_rev, rev.c.creativity_scoring), else_=_TYPE.c.creativity_scoring).label(
                        "creativity_scoring"
                    ),
                )
                .select_from(
                    _SUB.join(_TYPE, _SUB.c.activity_type_id == _TYPE.c.id).outerjoin(
                        rev,
                        sa.and_(
                            rev.c.activity_type_id == _SUB.c.activity_type_id,
                            rev.c.version == _SUB.c.type_version,
                        ),
                    )
                )
                .where(sa.and_(_SUB.c.id == submission_id, _SUB.c.deleted_at.is_(None)))
            )
        ).first()
        if row is None:
            return None
        return SubmissionForJudging(
            id=row.id,
            chatroom_id=row.chatroom_id,
            project_id=row.project_id,
            payload=dict(row.payload or {}),
            judge_status=row.judge_status,
            payload_schema=dict(row.payload_schema or {}),
            creativity_scoring=dict(row.creativity_scoring) if row.creativity_scoring is not None else None,
        )

    async def record_judgement(
        self,
        *,
        submission_id: uuid.UUID,
        status: JudgeStatus,
        scores: dict[str, Any] | None,
        reason: str | None,
        judged_at: dt.datetime,
    ) -> bool:
        """Write the judge's outcome, only over ``pending``: a late job after the
        watchdog swept the row, or a second delivery, is a no-op."""
        result = await self._db.execute(
            _SUB.update()
            .where(
                sa.and_(
                    _SUB.c.id == submission_id,
                    _SUB.c.judge_status == JudgeStatus.PENDING.value,
                )
            )
            .values(judge_status=status.value, judge_scores=scores, judge_reason=reason, judged_at=judged_at)
        )
        return bool(rowcount(result))

    async def sweep_stalled_judging(
        self, *, cutoff: dt.datetime, reason: str, swept_at: dt.datetime, limit: int = 500
    ) -> Sequence[tuple[uuid.UUID, uuid.UUID]]:
        """Move scoring still ``pending`` past ``cutoff`` to ``error``, returning
        each ``(id, chatroom_id)`` so the watchdog can invalidate that room's dashboard."""
        batch = (
            sa.select(_SUB.c.id)
            .where(
                sa.and_(
                    _SUB.c.judge_status == JudgeStatus.PENDING.value,
                    _SUB.c.created_at < cutoff,
                )
            )
            .limit(limit)
        )
        result = await self._db.execute(
            _SUB.update()
            .where(sa.and_(_SUB.c.judge_status == JudgeStatus.PENDING.value, _SUB.c.id.in_(batch)))
            .values(judge_status=JudgeStatus.ERROR.value, judge_reason=reason, judged_at=swept_at)
            .returning(_SUB.c.id, _SUB.c.chatroom_id)
        )
        return [(row.id, row.chatroom_id) for row in result]

    async def sweep_stalled(
        self, *, cutoff: dt.datetime, error_class: str, swept_at: dt.datetime, limit: int = 500
    ) -> Sequence[tuple[uuid.UUID, uuid.UUID]]:
        """Watchdog: move ``pending`` rows older than ``cutoff`` to ``error``,
        returning the ``(id, chatroom_id)`` of each transitioned row.

        The identities let the watchdog emit the same per-room ``activity.validated``
        event and ``activity`` workflow signal the completion path emits (F-20) —
        a bare rowcount forecloses that. Bounded per call; the ``pending``-only
        predicate leaves ``validated`` and already-``error`` rows untouched
        (R30.06). ``validated_at`` records when the timeout was actually observed
        (``swept_at``), not the TTL boundary."""
        batch = (
            sa.select(_SUB.c.id)
            .where(
                sa.and_(
                    _SUB.c.validation_status == ValidationStatus.PENDING.value,
                    _SUB.c.created_at < cutoff,
                )
            )
            .limit(limit)
        )
        result = await self._db.execute(
            _SUB.update()
            .where(
                sa.and_(
                    _SUB.c.validation_status == ValidationStatus.PENDING.value,
                    _SUB.c.id.in_(batch),
                )
            )
            .values(
                validation_status=ValidationStatus.ERROR.value,
                error_class=error_class,
                validated_at=swept_at,
            )
            .returning(_SUB.c.id, _SUB.c.chatroom_id)
        )
        return [(row.id, row.chatroom_id) for row in result]

    async def list_recent_for_room(
        self, *, chatroom_id: uuid.UUID, limit: int
    ) -> Sequence[RecentActivityRow]:
        """Recent submissions in a room (most-recent-first, bounded) for the
        observer context provider — joined to session (subject) and type (key)."""
        rows = (
            await self._db.execute(
                sa.select(
                    _SUB.c.created_at,
                    _SESS.c.subject_user_id,
                    _SESS.c.subject_member_group_id,
                    _SUB.c.attempt_no,
                    _TYPE.c.key.label("type_key"),
                    _SUB.c.validation_status,
                    _SUB.c.is_valid,
                    _SUB.c.error_class,
                    _SUB.c.agent_digest,
                    # Both read only to answer where the digest came from, and
                    # dropped here — no payload value reaches `RecentActivityRow`,
                    # and the kind is a trust question, not a fact about the row.
                    _SUB.c.payload,
                    _TYPE.c.validator_kind,
                    _TYPE.c.validator_config,
                    _TYPE.c.expose_payload_to_agent,
                )
                .select_from(
                    _SUB.join(_SESS, _SESS.c.id == _SUB.c.session_id).join(
                        _TYPE, _TYPE.c.id == _SUB.c.activity_type_id
                    )
                )
                .where(sa.and_(_SUB.c.chatroom_id == chatroom_id, _SUB.c.deleted_at.is_(None)))
                .order_by(_SUB.c.created_at.desc(), _SUB.c.id.desc())
                .limit(limit)
            )
        ).all()
        out: list[RecentActivityRow] = []
        for r in rows:
            computed = _digest_is_computed(r.agent_digest, r.payload, r.validator_kind)
            # Only the named values leave this method; the payload itself is dropped.
            quoted = (
                quoted_values(r.payload or {}, r.validator_config or {})
                if computed and r.expose_payload_to_agent
                else ()
            )
            out.append(
                RecentActivityRow(
                    created_at=r.created_at,
                    subject_user_id=r.subject_user_id,
                    subject_member_group_id=r.subject_member_group_id,
                    attempt_no=r.attempt_no,
                    type_key=r.type_key,
                    validation_status=ValidationStatus(r.validation_status),
                    is_valid=r.is_valid,
                    error_class=r.error_class,
                    agent_digest=r.agent_digest,
                    expose_payload_to_agent=r.expose_payload_to_agent,
                    digest_is_computed=computed,
                    quoted=quoted,
                )
            )
        return out

    async def list_filtered(
        self,
        *,
        chatroom_id: uuid.UUID,
        session_id: uuid.UUID | None = None,
        subject_user_id: uuid.UUID | None = None,
        limit: int,
        offset: int,
    ) -> Sequence[ActivitySubmission]:
        """Paginated submissions in a room, optionally narrowed to a session or
        subject (subject via the session join)."""
        stmt = sa.select(*_SUB_COLS).where(
            sa.and_(_SUB.c.chatroom_id == chatroom_id, _SUB.c.deleted_at.is_(None))
        )
        if session_id is not None:
            stmt = stmt.where(_SUB.c.session_id == session_id)
        if subject_user_id is not None:
            stmt = stmt.where(
                _SUB.c.session_id.in_(sa.select(_SESS.c.id).where(_SESS.c.subject_user_id == subject_user_id))
            )
        stmt = stmt.order_by(_SUB.c.created_at.desc(), _SUB.c.id.desc()).limit(limit).offset(offset)
        rows = (await self._db.execute(stmt)).all()
        return [_row_to_submission(r) for r in rows]

    async def aggregate(
        self,
        *,
        chatroom_id: uuid.UUID,
        session_id: uuid.UUID | None = None,
        subject_user_id: uuid.UUID | None = None,
    ) -> ActivityAggregate:
        """Counts, error-class histogram, and latency stats in one grouped query
        (R30.10). The histogram is a correlated ``jsonb_object_agg`` scalar
        subquery over the same filter, keeping it a single round-trip."""
        where = sa.and_(_SUB.c.chatroom_id == chatroom_id, _SUB.c.deleted_at.is_(None))
        if session_id is not None:
            where = sa.and_(where, _SUB.c.session_id == session_id)
        if subject_user_id is not None:
            where = sa.and_(
                where,
                _SUB.c.session_id.in_(
                    sa.select(_SESS.c.id).where(_SESS.c.subject_user_id == subject_user_id)
                ),
            )

        hist_inner = (
            sa.select(_SUB.c.error_class.label("ec"), sa.func.count().label("cnt"))
            .where(sa.and_(where, _SUB.c.error_class.isnot(None)))
            .group_by(_SUB.c.error_class)
            .subquery()
        )
        hist_scalar = (
            sa.select(
                sa.func.coalesce(
                    sa.func.jsonb_object_agg(hist_inner.c.ec, hist_inner.c.cnt),
                    sa.text("'{}'::jsonb"),
                )
            )
            .select_from(hist_inner)
            .scalar_subquery()
        )

        row = (
            await self._db.execute(
                sa.select(
                    sa.func.count().label("total"),
                    sa.func.count().filter(_SUB.c.is_valid.is_(True)).label("valid_count"),
                    sa.func.count()
                    .filter(_SUB.c.validation_status == ValidationStatus.ERROR.value)
                    .label("error_count"),
                    sa.func.count()
                    .filter(_SUB.c.validation_status == ValidationStatus.PENDING.value)
                    .label("pending_count"),
                    sa.func.avg(_SUB.c.latency_ms).label("latency_avg"),
                    sa.func.min(_SUB.c.latency_ms).label("latency_min"),
                    sa.func.max(_SUB.c.latency_ms).label("latency_max"),
                    hist_scalar.label("histogram"),
                ).where(where)
            )
        ).one()

        return ActivityAggregate(
            total=int(row.total or 0),
            valid_count=int(row.valid_count or 0),
            error_count=int(row.error_count or 0),
            pending_count=int(row.pending_count or 0),
            error_class_histogram={str(k): int(v) for k, v in dict(row.histogram or {}).items()},
            latency_avg_ms=float(row.latency_avg) if row.latency_avg is not None else None,
            latency_min_ms=int(row.latency_min) if row.latency_min is not None else None,
            latency_max_ms=int(row.latency_max) if row.latency_max is not None else None,
        )

    # -- Presentation-block aggregates ([R28.17]) ---------------------------- #

    async def count_field_fills(
        self, *, chatroom_id: uuid.UUID, activity_type_id: uuid.UUID, field_names: Sequence[str]
    ) -> tuple[int, dict[str, int]]:
        """``(submissions counted, {field name: how many answered it})``.

        Only submissions whose ``sub_scores`` carries a ``filled_fields`` **array**
        are in scope, for both the denominator and every tally. A room that adopted
        the coverage validator mid-course therefore reports the population the
        figure is actually about, rather than silently reading every earlier
        submission as "answered nothing".

        One ``count(*) FILTER`` per declared field rather than a set-returning
        function over the array. ``jsonb_array_elements_text`` raises on a value
        that is not an array, and a comma-join SRF is expanded before ``WHERE``
        runs, so the guard could not protect it; ``@>`` is simply false for a
        non-array and needs no guard at all.

        ``@>`` against a one-element array — ``'["home"]'`` — is the containment
        form for "this array holds this string". PostgreSQL-specific, hence the
        ``db``-tier test (backend/CLAUDE.md).
        """
        scoped = sa.and_(
            _SUB.c.chatroom_id == chatroom_id,
            _SUB.c.activity_type_id == activity_type_id,
            _SUB.c.deleted_at.is_(None),
            sa.func.jsonb_typeof(_SUB.c.sub_scores[FILLED_FIELDS_SUB_SCORE]) == "array",
        )
        filled_fields = sa.type_coerce(_SUB.c.sub_scores[FILLED_FIELDS_SUB_SCORE], pg.JSONB)
        columns: list[sa.ColumnElement[Any]] = [sa.func.count().label("submissions")]
        # Positional labels: a property name is owner-authored and may be anything,
        # including something that collides with `submissions` or another field's
        # name after SQL identifier folding.
        columns.extend(
            sa.func.count()
            .filter(filled_fields.contains(sa.cast(sa.literal(json.dumps([name])), pg.JSONB)))
            .label(f"f{i}")
            for i, name in enumerate(field_names)
        )
        row = (await self._db.execute(sa.select(*columns).where(scoped))).one()
        counted = int(row.submissions or 0)
        return counted, {name: int(getattr(row, f"f{i}") or 0) for i, name in enumerate(field_names)}

    async def attempt_summary_rows(
        self,
        *,
        chatroom_id: uuid.UUID,
        activity_type_id: uuid.UUID | None,
        limit: int,
    ) -> tuple[int, list[AttemptSummaryRow], bool]:
        """``(submissions in scope, one row per subject, was the listing cut short)``.

        Newest activity first. ``limit + 1`` rows are fetched so the caller can say
        the listing was truncated instead of presenting a short table as the whole
        room; the extra row is dropped here rather than handed up, so no caller has
        to know about the off-by-one.

        Ordering is by the subject's most recent submission, not by attempt count:
        a table sorted by tries reads as a ranking, and this data does not support
        one.

        Returns domain rows, like :meth:`list_recent_for_room` — a SQLAlchemy
        ``Row`` must not reach the application layer. The code is applied here for
        the same reason: it is the only form of the subject that leaves this method.
        """
        # A seated agent is no participant in this table ([R30.58]).
        scoped = sa.and_(
            _SUB.c.chatroom_id == chatroom_id, _SUB.c.deleted_at.is_(None), _SUB.c.producer_kind != _AGENT
        )
        if activity_type_id is not None:
            scoped = sa.and_(scoped, _SUB.c.activity_type_id == activity_type_id)

        joined = _SUB.join(_SESS, _SESS.c.id == _SUB.c.session_id)
        # The subject is the PAIR, not either column ([R30.39]). Partitioning on
        # `subject_user_id` alone would collapse every group's rows into one NULL
        # bucket -- several groups reported as a single participant, with a code
        # that cannot be built. Both PostgreSQL constructs used here (DISTINCT ON
        # and the window PARTITION BY) treat NULLs as equal, so a personal row
        # keys on `(uid, NULL)` and a group row on `(NULL, gid)`, and the two
        # populations never meet.
        subject = (_SESS.c.subject_user_id, _SESS.c.subject_member_group_id)
        latest = (
            sa.select(
                *subject,
                _SUB.c.validation_status,
                _SUB.c.is_valid,
                _SUB.c.error_class,
                _SUB.c.created_at.label("last_at"),
                sa.func.max(_SUB.c.attempt_no).over(partition_by=subject).label("attempts"),
                sa.func.count().over(partition_by=subject).label("submissions"),
            )
            .select_from(joined)
            .where(scoped)
            # Window functions are evaluated before DISTINCT ON, so `attempts` and
            # `submissions` cover the subject's whole set even though only their
            # newest row survives.
            .distinct(*subject)
            .order_by(*subject, _SUB.c.created_at.desc(), _SUB.c.id.desc())
            .subquery()
        )
        rows = (
            await self._db.execute(
                sa.select(latest)
                .order_by(
                    latest.c.last_at.desc(),
                    latest.c.subject_user_id,
                    latest.c.subject_member_group_id,
                )
                .limit(limit + 1)
            )
        ).all()

        total = (
            await self._db.execute(sa.select(sa.func.count()).select_from(joined).where(scoped))
        ).scalar_one()
        return int(total or 0), [_row_to_attempt_summary(r) for r in rows[:limit]], len(rows) > limit

    # -- Teacher dashboard aggregates ([R33.01]) ----------------------------- #

    async def round_aggregates(
        self,
        *,
        activation_ids: Sequence[uuid.UUID],
    ) -> list[RoundDashboardAggregate]:
        if not activation_ids:
            return []
        joined = _SUB.join(_SESS, _SESS.c.id == _SUB.c.session_id)
        stmt = (
            sa.select(
                _SESS.c.activation_id,
                sa.func.count().label("total"),
                sa.func.count().filter(_SUB.c.is_valid.is_(True)).label("valid_count"),
                sa.func.max(_SUB.c.created_at).filter(_SUB.c.is_valid.is_(True)).label("last_valid_at"),
            )
            .select_from(joined)
            .where(
                sa.and_(
                    _SESS.c.activation_id.in_(list(activation_ids)),
                    _SUB.c.deleted_at.is_(None),
                    # A seated agent is no student ([R30.58]).
                    _SUB.c.producer_kind != _AGENT,
                )
            )
            .group_by(_SESS.c.activation_id)
        )
        rows = (await self._db.execute(stmt)).all()
        return [
            RoundDashboardAggregate(
                activation_id=r.activation_id,
                total_submissions=int(r.total or 0),
                valid_count=int(r.valid_count or 0),
                last_valid_submission_at=r.last_valid_at,
            )
            for r in rows
        ]

    async def creativity_for_rooms(self, *, chatroom_ids: Sequence[uuid.UUID]) -> list[SubjectCreativity]:
        """Per-subject creativity means and latest judge state, per room.

        Two grouped reads over the rooms' submissions of scored types; both use
        ``DISTINCT ON`` so a subject's resubmissions within one round count once.
        """
        if not chatroom_ids:
            return []
        rooms = list(chatroom_ids)
        joined = _SUB.join(_SESS, _SESS.c.id == _SUB.c.session_id)
        subject = sa.func.coalesce(_SESS.c.subject_member_group_id, _SESS.c.subject_user_id)
        live = sa.and_(
            _SUB.c.chatroom_id.in_(rooms), _SUB.c.deleted_at.is_(None), _SUB.c.producer_kind != _AGENT
        )

        latest_scored = (
            sa.select(
                _SUB.c.chatroom_id,
                subject.label("subject_id"),
                _SUB.c.judge_scores,
            )
            .select_from(joined)
            .where(sa.and_(live, _SUB.c.judge_status == JudgeStatus.SCORED.value))
            .distinct(_SUB.c.chatroom_id, _SESS.c.activation_id, subject)
            .order_by(
                _SUB.c.chatroom_id, _SESS.c.activation_id, subject, _SUB.c.created_at.desc(), _SUB.c.id.desc()
            )
            .subquery()
        )

        def _mean(dimension: str) -> sa.ColumnElement[Any]:
            value = latest_scored.c.judge_scores[dimension].astext.cast(sa.Numeric)
            return sa.func.avg(value).label(dimension)

        means = (
            await self._db.execute(
                sa.select(
                    latest_scored.c.chatroom_id,
                    latest_scored.c.subject_id,
                    sa.func.count().label("scored_rounds"),
                    *(_mean(d) for d in _CREATIVITY_DIMENSIONS),
                ).group_by(latest_scored.c.chatroom_id, latest_scored.c.subject_id)
            )
        ).all()
        last = (
            await self._db.execute(
                sa.select(
                    _SUB.c.chatroom_id,
                    subject.label("subject_id"),
                    _SUB.c.judge_status,
                    _SUB.c.judge_reason,
                )
                .select_from(joined)
                .where(sa.and_(live, _SUB.c.judge_status.is_not(None)))
                .distinct(_SUB.c.chatroom_id, subject)
                .order_by(_SUB.c.chatroom_id, subject, _SUB.c.created_at.desc(), _SUB.c.id.desc())
            )
        ).all()

        by_key: dict[tuple[uuid.UUID, uuid.UUID], dict[str, Any]] = {}
        for r in last:
            by_key[(r.chatroom_id, r.subject_id)] = {
                "last_status": r.judge_status,
                "last_reason": r.judge_reason,
            }
        for r in means:
            entry = by_key.setdefault(
                (r.chatroom_id, r.subject_id), {"last_status": None, "last_reason": None}
            )
            entry["scored_rounds"] = int(r.scored_rounds or 0)
            for d in _CREATIVITY_DIMENSIONS:
                value = getattr(r, d)
                entry[d] = float(value) if value is not None else None
        return [
            SubjectCreativity(
                chatroom_id=room_id,
                subject_id=subject_id,
                scored_rounds=entry.get("scored_rounds", 0),
                **{d: entry.get(d) for d in _CREATIVITY_DIMENSIONS},
                last_status=entry["last_status"],
                last_reason=entry["last_reason"],
            )
            for (room_id, subject_id), entry in by_key.items()
        ]

    async def submitted_groups(self, *, activation_id: uuid.UUID) -> list[GroupSubmissionState]:
        """The groups that have submitted in one round, longest-standing first ([R30.44])."""
        joined = _SUB.join(_SESS, _SESS.c.id == _SUB.c.session_id)
        rows = (
            await self._db.execute(
                sa.select(
                    _SESS.c.subject_member_group_id,
                    sa.func.count().label("submissions"),
                    sa.func.max(_SUB.c.created_at).label("last_at"),
                )
                .select_from(joined)
                .where(
                    sa.and_(
                        _SESS.c.activation_id == activation_id,
                        _SESS.c.subject_member_group_id.is_not(None),
                        _SUB.c.deleted_at.is_(None),
                    )
                )
                .group_by(_SESS.c.subject_member_group_id)
                .order_by(sa.func.min(_SUB.c.created_at), _SESS.c.subject_member_group_id)
            )
        ).all()
        return [
            GroupSubmissionState(
                member_group_id=r.subject_member_group_id,
                submissions=int(r.submissions or 0),
                last_submitted_at=r.last_at,
            )
            for r in rows
        ]

    async def valid_individual_subjects(self, *, activation_id: uuid.UUID) -> set[uuid.UUID]:
        """People (user or guest ids) holding a valid submission in one round ([R15.28]).

        Individual sessions only: a group row says nothing about which members
        wrote it.
        """
        joined = _SUB.join(_SESS, _SESS.c.id == _SUB.c.session_id)
        rows = (
            await self._db.execute(
                sa.select(_SESS.c.subject_user_id)
                .select_from(joined)
                .where(
                    sa.and_(
                        _SESS.c.activation_id == activation_id,
                        _SESS.c.subject_member_group_id.is_(None),
                        _SESS.c.subject_user_id.is_not(None),
                        _SUB.c.deleted_at.is_(None),
                        _SUB.c.is_valid.is_(True),
                    )
                )
                .distinct()
            )
        ).all()
        return {r.subject_user_id for r in rows}

    async def valid_counts_since(self, *, activation_id: uuid.UUID, since: dt.datetime) -> tuple[int, int]:
        """``(since_then, in_round)`` valid submissions, individual and group alike.

        The submission wake's notice ([R15.28]); counted by ``created_at``, so an
        asynchronously validated submission counts in the window it was made in.
        """
        joined = _SUB.join(_SESS, _SESS.c.id == _SUB.c.session_id)
        row = (
            await self._db.execute(
                sa.select(
                    sa.func.count().filter(_SUB.c.created_at >= since).label("since_then"),
                    sa.func.count().label("in_round"),
                )
                .select_from(joined)
                .where(
                    sa.and_(
                        _SESS.c.activation_id == activation_id,
                        _SUB.c.deleted_at.is_(None),
                        _SUB.c.is_valid.is_(True),
                    )
                )
            )
        ).one()
        return int(row.since_then), int(row.in_round)

    async def round_subject_counts(self, *, activation_ids: Sequence[uuid.UUID]) -> list[RoundSubjectCount]:
        """Valid-only per-subject counts for the requested activity rounds."""
        if not activation_ids:
            return []
        joined = _SUB.join(_SESS, _SESS.c.id == _SUB.c.session_id)
        subject_id = sa.func.coalesce(_SESS.c.subject_member_group_id, _SESS.c.subject_user_id)
        subject_kind = sa.case(
            (_SESS.c.subject_member_group_id.is_not(None), SubjectKind.MEMBER_GROUP.value),
            else_=_SESS.c.subject_kind,
        )
        stmt = (
            sa.select(
                _SESS.c.activation_id,
                subject_kind.label("subject_kind"),
                subject_id.label("subject_id"),
                sa.func.count().label("valid_count"),
                sa.func.max(_SUB.c.created_at).label("last_valid_at"),
            )
            .select_from(joined)
            .where(
                sa.and_(
                    _SESS.c.activation_id.in_(list(activation_ids)),
                    _SUB.c.deleted_at.is_(None),
                    _SUB.c.is_valid.is_(True),
                    subject_id.is_not(None),
                    _SESS.c.subject_kind != _AGENT,
                )
            )
            .group_by(_SESS.c.activation_id, subject_kind, subject_id)
        )
        rows = (await self._db.execute(stmt)).all()
        return [
            RoundSubjectCount(
                activation_id=r.activation_id,
                subject_kind=SubjectKind(r.subject_kind),
                subject_id=r.subject_id,
                valid_count=int(r.valid_count or 0),
                last_valid_submission_at=r.last_valid_at,
            )
            for r in rows
        ]

    async def timeseries_for_rooms(
        self,
        *,
        chatroom_ids: Sequence[uuid.UUID],
        since: dt.datetime,
        bucket_seconds: int,
    ) -> list[TimeseriesBucket]:
        if not chatroom_ids:
            return []
        bucket_expr = sa.func.to_timestamp(
            sa.func.floor(sa.func.extract("epoch", _SUB.c.created_at) / bucket_seconds) * bucket_seconds
        ).label("bucket")
        stmt = (
            sa.select(
                _SUB.c.chatroom_id,
                bucket_expr,
                sa.func.count().label("cnt"),
            )
            .where(
                sa.and_(
                    _SUB.c.chatroom_id.in_(list(chatroom_ids)),
                    _SUB.c.deleted_at.is_(None),
                    _SUB.c.is_valid.is_(True),
                    _SUB.c.created_at >= since,
                    _SUB.c.producer_kind != _AGENT,
                )
            )
            .group_by(_SUB.c.chatroom_id, sa.text("bucket"))
            .order_by(sa.text("bucket"))
        )
        rows = (await self._db.execute(stmt)).all()
        return [
            TimeseriesBucket(
                chatroom_id=r.chatroom_id,
                bucket=r.bucket,
                count=int(r.cnt),
            )
            for r in rows
        ]

    async def list_for_research_export(
        self,
        *,
        chatroom_ids: list[uuid.UUID],
        created_after: dt.datetime | None = None,
        created_before: dt.datetime | None = None,
    ) -> list[Any]:
        """Submissions for the research data export ([R33.10]).

        Returns the joined projection (submission + session + type) needed for
        the de-identified CSV. Ordered chronologically so the CSV is stable.
        """
        from contexts.activities.domain.models import ResearchExportSubmission

        clauses: list[sa.ColumnElement[bool]] = [
            _SUB.c.chatroom_id.in_(chatroom_ids),
            _SUB.c.deleted_at.is_(None),
        ]
        if created_after:
            clauses.append(_SUB.c.created_at >= created_after)
        if created_before:
            clauses.append(_SUB.c.created_at < created_before)

        rev = t.activity_type_revisions
        act = t.activity_activations
        j = (
            _SUB.join(_TYPE, _SUB.c.activity_type_id == _TYPE.c.id)
            .join(_SESS, _SUB.c.session_id == _SESS.c.id)
            # Outer: a pre-0077 session has no activation, and its row still exports.
            .outerjoin(act, act.c.id == _SESS.c.activation_id)
            .outerjoin(
                rev,
                sa.and_(
                    rev.c.activity_type_id == _SUB.c.activity_type_id,
                    rev.c.version == _SUB.c.type_version,
                ),
            )
        )

        stmt = (
            sa.select(
                _SUB.c.chatroom_id,
                _SUB.c.payload,
                _SUB.c.sub_scores,
                _SUB.c.attempt_no,
                _SUB.c.is_valid,
                _SUB.c.error_class,
                _SUB.c.latency_ms,
                _SUB.c.created_at,
                _TYPE.c.key.label("activity_type_key"),
                _SUB.c.activity_type_id,
                _SUB.c.type_version,
                _SUB.c.judge_status,
                _SUB.c.judge_scores,
                # The schema the row was submitted under, so the builder's column
                # union spans every revision present (spec section 5). The type's
                # current schema stands in where the version is unknown or has no
                # revision row (D-15).
                sa.func.coalesce(rev.c.payload_schema, _TYPE.c.payload_schema).label("payload_schema"),
                _SESS.c.subject_user_id,
                _SESS.c.subject_member_group_id,
                _SESS.c.subject_kind,
                _SESS.c.activation_id,
                act.c.created_at.label("round_started_at"),
                act.c.brief.label("round_brief"),
            )
            .select_from(j)
            .where(sa.and_(*clauses))
            .order_by(_SUB.c.created_at)
        )
        rows = (await self._db.execute(stmt)).all()
        return [
            ResearchExportSubmission(
                chatroom_id=r.chatroom_id,
                subject_user_id=r.subject_user_id,
                subject_member_group_id=r.subject_member_group_id,
                activity_type_key=r.activity_type_key,
                attempt_no=r.attempt_no,
                is_valid=r.is_valid,
                error_class=r.error_class,
                latency_ms=r.latency_ms,
                created_at=r.created_at,
                payload=dict(r.payload or {}),
                sub_scores=dict(r.sub_scores or {}),
                # A group row keeps the column's 'user' default (0098), so the
                # group id decides.
                subject_kind="group" if r.subject_member_group_id else r.subject_kind,
                activity_type_id=r.activity_type_id,
                payload_fields=_declared_properties(r.payload_schema),
                type_version=r.type_version,
                judge_status=r.judge_status,
                judge_scores=dict(r.judge_scores) if r.judge_scores is not None else None,
                activation_id=r.activation_id,
                round_started_at=r.round_started_at,
                round_brief=r.round_brief,
            )
            for r in rows
        ]


def _declared_properties(payload_schema: Any) -> tuple[str, ...]:
    from contexts.activities.domain.property_order import ordered_properties

    return tuple(name for name, _ in ordered_properties(payload_schema))


__all__ = ["ActivitySubmissionRepository"]
