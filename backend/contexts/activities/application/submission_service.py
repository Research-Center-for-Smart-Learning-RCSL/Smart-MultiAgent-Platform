"""Submission lifecycle: submit, validation write-back, watchdog sweep (§30).

``submit`` runs in the request transaction (the route commits once): resolve/open
the session and assign ``attempt_no`` under ``FOR UPDATE``, validate the payload
against the type schema, run the in-process validator synchronously (or persist
``pending`` for mcp/webhook), echo a SYSTEM message, and audit. WS emit + the
async enqueue are post-commit (route-side). ``record_validation`` /
``record_validation_error`` are the worker write-backs and are idempotent
(transition only from ``pending``). ``sweep_stalled`` is the watchdog.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession

from contexts.activities.application.ports import ActivityActivationRepository
from contexts.activities.application.reachability import resolve_reachable_type
from contexts.activities.application.session_service import _ensure_subject_is_caller
from contexts.activities.application.subject_identity import is_guest_subject
from contexts.activities.application.validators.in_process import InProcessValidator
from contexts.activities.application.validators.schema import payload_errors
from contexts.activities.domain.agent_digest import build_agent_digest
from contexts.activities.domain.creativity_judge import (
    JUDGE_TIMEOUT,
    MAX_JUDGED_ATTEMPTS_PER_SESSION,
    SKIP_JUDGE_CAP,
    JudgeStatus,
)
from contexts.activities.domain.errors import (
    ActivityNotActive,
    ActivityTypeNotFound,
    SessionNotFound,
    SubmissionNotFound,
    SubmissionPayloadInvalid,
)
from contexts.activities.domain.game.errors import GameSubmissionRefused
from contexts.activities.domain.models import (
    ActivityActivation,
    ActivitySession,
    ActivitySubmission,
    ActivityType,
    GroupKind,
    SubjectKind,
    SubmissionForJudging,
    ValidationResult,
    ValidationStatus,
    ValidatorKind,
)
from contexts.activities.infrastructure.repositories.optin_repo import (
    ProjectActivityTypeOptInRepository,
)
from contexts.activities.infrastructure.repositories.session_repo import ActivitySessionRepository
from contexts.activities.infrastructure.repositories.submission_repo import (
    ActivitySubmissionRepository,
)
from contexts.activities.infrastructure.repositories.type_repo import ActivityTypeRepository
from contexts.conversation.interfaces.facade import ConversationFacade
from shared_kernel import audit
from shared_kernel.auth.clients import now

_ECHO_TYPE = "activity_submission"
_MAX_ECHO_ERRORS = 5
_ROLLING_WINDOW_SECONDS = 60


def _ensure_payload_valid(payload_schema: dict[str, Any], payload: dict[str, object]) -> None:
    errors = payload_errors(payload_schema, dict(payload))
    if errors:
        raise SubmissionPayloadInvalid("; ".join(errors[:_MAX_ECHO_ERRORS]))


@dataclass(frozen=True, slots=True)
class _Verdict:
    status: ValidationStatus
    is_valid: bool | None
    error_class: str | None
    sub_scores: dict[str, Any]
    latency_ms: int | None
    validated_at: datetime | None
    detail: str | None


def _retain_until(activity_type: ActivityType, created_ts: datetime) -> datetime | None:
    if not activity_type.retention_days:
        return None
    return created_ts + timedelta(days=activity_type.retention_days)


class SubmissionService:
    def __init__(self, db: AsyncSession, *, activation_repo: ActivityActivationRepository) -> None:
        self._db = db
        self._type_repo = ActivityTypeRepository(db)
        self._optin_repo = ProjectActivityTypeOptInRepository(db)
        self._activation_repo = activation_repo
        self._session_repo = ActivitySessionRepository(db)
        self._sub_repo = ActivitySubmissionRepository(db)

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
        # ``producer_is_guest``: the producer is always the caller, so the route
        # knows it; the subject's kind is resolved from its id when a session is
        # opened, since an admin may submit for a guest ([R30.26], 0098).
        # Tenant isolation: the type must be reachable from the room's project —
        # its own, or a platform type the project opted into ([R30.33]). Missing,
        # cross-project, or not-opted-in all → NotFound (never leak another
        # tenant's type, and never confirm an example the project has not enabled).
        activity_type = await resolve_reachable_type(
            type_reader=self._type_repo,
            optin_reader=self._optin_repo,
            activity_type_id=activity_type_id,
            project_id=project_id,
        )
        # A game's turns are recorded by the game with server-built payloads; a
        # participant-supplied one would be a forged move in the research data.
        if activity_type.is_game:
            raise GameSubmissionRefused(str(activity_type_id))
        # A submission writes into a per-subject attempt history, so a member may
        # only submit as themselves (caller_user_id=None is the admin arm). Ordered
        # AFTER the type isolation so a cross-tenant probe still 404s on the type.
        _ensure_subject_is_caller(subject_user_id, caller_user_id)

        # Hold the active row through the transaction. The facilitator's guarded
        # UPDATE must contend on this lock, so it cannot commit an end between
        # this check and the authoritative submission insert.
        activation = await self._activation_repo.get_active_for_update(chatroom_id)
        if activation is None or activation.activity_type_id != activity_type_id:
            raise ActivityNotActive(str(activity_type_id))

        _ensure_payload_valid(activity_type.payload_schema, payload)

        session = await self._resolve_session(
            activation=activation,
            subject_user_id=subject_user_id,
            session_id=session_id,
        )
        return await self._record(
            activity_type=activity_type,
            session=session,
            chatroom_id=chatroom_id,
            producer_user_id=producer_user_id,
            payload=payload,
            actor_user_id=actor_user_id,
            actor_ip=actor_ip,
            request_id=request_id,
            producer_is_guest=producer_is_guest,
        )

    async def submit_for_group(
        self,
        *,
        activity_type: ActivityType,
        activation: ActivityActivation,
        member_group_id: uuid.UUID,
        group_name: str | None,
        proposer_user_id: uuid.UUID,
        payload: dict[str, object],
        actor_user_id: uuid.UUID,
        actor_ip: str | None,
        request_id: uuid.UUID | None = None,
        group_kind: GroupKind = GroupKind.MEMBER_GROUP,
        proposer_is_guest: bool = False,
        actor_is_guest: bool = False,
    ) -> tuple[ActivitySubmission, dict[str, Any]]:
        """Record an accepted group proposal as this group's submission ([R30.41]).

        Reached ONLY from the proposal service's accept path, which is what makes
        the consent check structurally unavoidable rather than a rule this method
        has to remember: there is no route that calls it.

        The caller has already resolved the type, holds the activation row ``FOR
        UPDATE``, and has established that the group is reachable from the room
        and that the threshold was met -- so the tenancy and consent gates are
        deliberately absent here rather than duplicated. What is NOT skipped is
        the payload check: the type may have been edited between the proposal and
        its acceptance, and re-running it costs one call.

        ``producer_user_id`` is the proposer. The other members approved the text;
        they did not write it, and the record says which.

        ACCEPTANCE IS THE GROUP'S "I AM FINISHED". [R30.22]'s declaration is a
        per-subject fact and ``count_for_activation`` splits the facilitator's
        progress line on it -- but a group subject can never reach the toggle that
        sets it: ``set_completed``'s only route runs through
        ``_ensure_subject_is_caller``, which a group session is refused by
        construction, and the panel hides the control in group mode for the same
        reason. Left unstamped, every group that had already answered was reported
        as "still working" for the rest of the round and the count never converged.
        A group has no equivalent of "declared done, then kept working", so the
        accepted proposal is the declaration -- which is the decision the dossier's
        FU-4 left open.
        """
        _ensure_payload_valid(activity_type.payload_schema, payload)
        session = await self._resolve_group_session(
            activation=activation, member_group_id=member_group_id, group_kind=group_kind
        )
        recorded = await self._record(
            activity_type=activity_type,
            session=session,
            chatroom_id=activation.chatroom_id,
            producer_user_id=proposer_user_id,
            payload=payload,
            actor_user_id=actor_user_id,
            actor_ip=actor_ip,
            request_id=request_id,
            subject_label=group_name,
            producer_is_guest=proposer_is_guest,
            # The deciding voter, not the proposer, is this audit row's actor.
            actor_is_guest=actor_is_guest,
        )
        # After `_record`, not before: it clears the declaration on any session
        # that carried one, and stamping first would have it cleared again.
        await self._session_repo.set_completed(session.id, completed=True)
        return recorded

    async def _pin_definition(self, activity_type: ActivityType, payload: dict[str, object]) -> ActivityType:
        """The definition this submission is recorded under, held until commit.

        The shared definition lock makes a concurrent behavioural edit wait for this
        transaction, so the stored ``type_version`` cannot be replaced before the
        submission commits. An edit that committed after the caller loaded the
        type but before the lock is seen here as a newer version: the type is
        reloaded and the payload re-checked, so the validator, the stored version
        and the definition the payload was checked against all agree.
        """
        locked = await self._type_repo.lock_version(activity_type.id)
        if locked is None:
            raise ActivityTypeNotFound(str(activity_type.id))
        if locked == activity_type.version:
            return activity_type
        current = await self._type_repo.get(activity_type.id)
        if current is None:
            raise ActivityTypeNotFound(str(activity_type.id))
        _ensure_payload_valid(current.payload_schema, payload)
        return current

    async def _initial_judge_state(
        self, activity_type: ActivityType, session_id: uuid.UUID
    ) -> tuple[JudgeStatus | None, str | None]:
        """``pending`` for a scored type until the session's cap, then ``skipped``.

        Counted under the session lock ``_record`` already holds, so two
        concurrent attempts cannot both take the last judged slot.
        """
        if activity_type.creativity_scoring is None:
            return None, None
        judged = await self._sub_repo.count_judged_in_session(session_id)
        if judged >= MAX_JUDGED_ATTEMPTS_PER_SESSION:
            return JudgeStatus.SKIPPED, SKIP_JUDGE_CAP
        return JudgeStatus.PENDING, None

    async def _verdict_for(
        self, activity_type: ActivityType, payload: dict[str, object], created_ts: datetime
    ) -> _Verdict:
        """Run the type's in-process validator now, or leave the verdict ``pending``."""
        if activity_type.validator_kind is not ValidatorKind.IN_PROCESS:
            return _Verdict(ValidationStatus.PENDING, None, None, {}, None, None, None)
        start = time.monotonic()
        try:
            result = await InProcessValidator(self._db).validate(
                activity_type=activity_type, payload=dict(payload)
            )
        except Exception:
            # A first-party scorer bug must not lose the participant's
            # submission: record it as ``error`` (mirrors the async path's
            # ValidatorUnavailable -> error) rather than 500-ing the request.
            # A DB error inside the scorer poisons the txn and still surfaces
            # on the insert below, which is the correct outcome for infra
            # failures.
            logger.bind(activity_type_id=str(activity_type.id)).warning(
                "in-process validator raised; recording error verdict", exc_info=True
            )
            return _Verdict(
                ValidationStatus.ERROR,
                None,
                "validator_error",
                {},
                int((time.monotonic() - start) * 1000),
                created_ts,
                None,
            )
        return _Verdict(
            ValidationStatus.VALIDATED,
            result.is_valid,
            result.error_class,
            result.sub_scores,
            int((time.monotonic() - start) * 1000),
            created_ts,
            result.detail,
        )

    async def record_game_turn(
        self,
        *,
        activity_type: ActivityType,
        session_id: uuid.UUID,
        chatroom_id: uuid.UUID,
        producer_user_id: uuid.UUID,
        producer_is_guest: bool,
        payload: dict[str, object],
        producer_is_agent: bool = False,
    ) -> uuid.UUID:
        """Record one committed game turn as a submission in the acting seat's session.

        A narrower path than :meth:`_record` on purpose: no room echo, because the
        board already shows the move and a message per turn would flood the room;
        no judge state, because a turn is counts and not an answer; and no activity
        signal, so a turn can neither wake an agent nor count toward the
        everyone-has-submitted rule. The caller holds the activation and game locks,
        which is what makes the attempt number safe; the session lock here is the
        same one a submission takes.
        """
        if await self._session_repo.lock_for_update(session_id) is None:
            raise SessionNotFound(str(session_id))
        attempt_no = await self._sub_repo.next_attempt_no(session_id)
        created_ts = now()
        verdict = await self._verdict_for(activity_type, payload, created_ts)
        return await self._sub_repo.insert(
            session_id=session_id,
            activity_type_id=activity_type.id,
            chatroom_id=chatroom_id,
            producer_user_id=producer_user_id,
            payload=dict(payload),
            attempt_no=attempt_no,
            validation_status=verdict.status,
            is_valid=verdict.is_valid,
            error_class=verdict.error_class,
            sub_scores=verdict.sub_scores,
            latency_ms=verdict.latency_ms,
            retain_until=_retain_until(activity_type, created_ts),
            validated_at=verdict.validated_at,
            agent_digest=build_agent_digest(payload=dict(payload), detail=verdict.detail),
            producer_is_guest=producer_is_guest,
            producer_is_agent=producer_is_agent,
            type_version=activity_type.version,
        )

    async def _record(
        self,
        *,
        activity_type: ActivityType,
        session: ActivitySession,
        chatroom_id: uuid.UUID,
        producer_user_id: uuid.UUID,
        payload: dict[str, object],
        actor_user_id: uuid.UUID,
        actor_ip: str | None,
        request_id: uuid.UUID | None,
        subject_label: str | None = None,
        producer_is_guest: bool = False,
        actor_is_guest: bool | None = None,
    ) -> tuple[ActivitySubmission, dict[str, Any]]:
        """Lock, number, validate, insert, echo and audit one submission.

        Everything both submit paths share, from a resolved session onwards. It
        is one method rather than two so a group submission cannot drift from an
        individual one in scoring, attempt numbering or audit -- the property
        AC-10 asserts.

        ``subject_label`` names the group in the room echo when there is one
        ([R30.08]); an individual submission passes ``None`` and the echo reads
        exactly as it always has.
        """
        activity_type = await self._pin_definition(activity_type, payload)
        activity_type_id = activity_type.id
        # Answering again retracts "I am finished" ([R30.22]): a participant who
        # declared themselves done and then kept working is not done, and making
        # them un-click first would be a second thing to get wrong. Guarded so the
        # ordinary submit costs no extra UPDATE.
        if session.completed_at is not None:
            await self._session_repo.set_completed(session.id, completed=False)
        # Serialize attempt numbering for concurrent submits to this session.
        locked = await self._session_repo.lock_for_update(session.id)
        if locked is None:  # pragma: no cover — resolved above in the same txn
            raise SessionNotFound(str(session.id))
        attempt_no = await self._sub_repo.next_attempt_no(session.id)

        created_ts = now()
        retain_until = _retain_until(activity_type, created_ts)

        verdict = await self._verdict_for(activity_type, payload, created_ts)
        validation_status = verdict.status
        is_valid = verdict.is_valid
        error_class = verdict.error_class
        sub_scores = verdict.sub_scores
        latency_ms = verdict.latency_ms
        validated_at = verdict.validated_at
        detail = verdict.detail

        # Always computed (payload-JSON fallback when no validator ``detail`` is
        # available yet); the two ActivityType flags gate presentation per
        # channel, not this write (agent_digest.py docstring).
        agent_digest = build_agent_digest(payload=dict(payload), detail=detail)
        judge_status, judge_reason = await self._initial_judge_state(activity_type, session.id)

        submission_id = await self._sub_repo.insert(
            session_id=session.id,
            activity_type_id=activity_type_id,
            chatroom_id=chatroom_id,
            producer_user_id=producer_user_id,
            payload=dict(payload),
            attempt_no=attempt_no,
            validation_status=validation_status,
            is_valid=is_valid,
            error_class=error_class,
            sub_scores=sub_scores,
            latency_ms=latency_ms,
            retain_until=retain_until,
            validated_at=validated_at,
            agent_digest=agent_digest,
            producer_is_guest=producer_is_guest,
            type_version=activity_type.version,
            judge_status=judge_status,
            judge_reason=judge_reason,
        )

        # Adversarial-review fix: a chat message visible to human participants
        # is necessarily visible to every agent reading that same room
        # transcript (SYSTEM-sender rows flow into every agent's history the
        # same as any other message — there is no agent-invisible chat
        # channel). So echo_includes_content can only ever ADD the digest to
        # what expose_payload_to_agent already allows agents to see; it must
        # never show content the type owner turned off for agents by putting
        # it in the shared transcript instead. Both flags must be true.
        show_in_echo = activity_type.echo_includes_content and activity_type.expose_payload_to_agent
        echo_agent_digest = agent_digest if show_in_echo else None
        await ConversationFacade(self._db).insert_system_message(
            chatroom_id=chatroom_id,
            content_md=_echo_text(
                activity_type,
                attempt_no,
                validation_status,
                is_valid,
                error_class,
                echo_agent_digest,
                subject_label=subject_label,
            ),
            message_type=_ECHO_TYPE,
            metadata={
                "submission_id": str(submission_id),
                "activity_type_key": activity_type.key,
                "attempt_no": attempt_no,
            },
        )
        await audit.emit(
            self._db,
            audit.AuditEvent(
                action="activity.submitted",
                actor_user_id=actor_user_id,
                actor_ip=actor_ip,
                resource_type="activity_submission",
                resource_id=submission_id,
                metadata={
                    "activity_type_id": str(activity_type_id),
                    "chatroom_id": str(chatroom_id),
                    "session_id": str(session.id),
                    "attempt_no": attempt_no,
                    "validation_status": validation_status.value,
                },
                request_id=request_id,
                # Tags the actor, not the subject. On the individual path the
                # producer is the caller; a group acceptance names its own actor.
                actor_guest_room_id=chatroom_id
                if (producer_is_guest if actor_is_guest is None else actor_is_guest)
                else None,
            ),
        )

        submission = await self._sub_repo.get(submission_id)
        if submission is None:  # pragma: no cover — just inserted
            raise SubmissionNotFound(str(submission_id))
        # Build the reactive-rules signal here from objects already in hand
        # (type + session were resolved above) so the route does not re-fetch
        # them post-commit. The rolling count runs in this transaction and sees
        # the just-inserted row (a session reads its own writes).
        signal_payload = _assemble_activity_signal(
            submission=submission,
            activity_type_key=activity_type.key,
            activity_type_scope=activity_type.scope.value,
            subject_user_id=session.subject_user_id,
            subject_member_group_id=session.subject_member_group_id,
            subject_kind=session.subject_kind,
            same_error_count=await self._same_error_count(submission, _ROLLING_WINDOW_SECONDS),
            window_seconds=_ROLLING_WINDOW_SECONDS,
        )
        return submission, signal_payload

    async def record_validation(
        self,
        *,
        submission_id: uuid.UUID,
        result: ValidationResult,
        latency_ms: int | None,
    ) -> bool:
        """Worker write-back for a completed async verdict — idempotent.

        ``result.detail`` (when the mcp/webhook validator supplied one) replaces
        the submit-time payload-fallback ``agent_digest`` with the richer
        description; a capped copy is passed so a large remote payload can never
        grow the stored digest past the shared limit."""
        changed = await self._sub_repo.record_validation(
            submission_id=submission_id,
            is_valid=result.is_valid,
            error_class=result.error_class,
            sub_scores=result.sub_scores,
            latency_ms=latency_ms,
            validated_at=now(),
            agent_digest=build_agent_digest(payload={}, detail=result.detail) if result.detail else None,
        )
        if changed:
            await audit.emit(
                self._db,
                audit.AuditEvent(
                    action="activity.validated",
                    resource_type="activity_submission",
                    resource_id=submission_id,
                    metadata={"validation_status": "validated", "is_valid": result.is_valid},
                ),
            )
        return changed

    async def record_validation_error(self, *, submission_id: uuid.UUID, error_class: str) -> bool:
        """Worker write-back when the validator could not run — idempotent."""
        changed = await self._sub_repo.record_error(
            submission_id=submission_id, error_class=error_class, validated_at=now()
        )
        if changed:
            await audit.emit(
                self._db,
                audit.AuditEvent(
                    action="activity.validated",
                    resource_type="activity_submission",
                    resource_id=submission_id,
                    metadata={"validation_status": "error", "error_class": error_class},
                ),
            )
        return changed

    async def sweep_stalled(
        self, *, ttl_seconds: int, error_class: str = "validation_timeout"
    ) -> Sequence[tuple[uuid.UUID, uuid.UUID]]:
        """Watchdog: move ``pending`` submissions older than the TTL to ``error``,
        returning the ``(id, chatroom_id)`` of each swept row so the watchdog can
        notify per room (F-20)."""
        swept_at = now()
        cutoff = swept_at - timedelta(seconds=ttl_seconds)
        return await self._sub_repo.sweep_stalled(cutoff=cutoff, error_class=error_class, swept_at=swept_at)

    async def get_submission_for_judging(self, submission_id: uuid.UUID) -> SubmissionForJudging | None:
        return await self._sub_repo.get_for_judging(submission_id)

    async def record_judgement(
        self,
        *,
        submission_id: uuid.UUID,
        status: JudgeStatus,
        scores: dict[str, Any] | None = None,
        reason: str | None = None,
        model: str | None = None,
    ) -> bool:
        """The judge job's write-back, idempotent over ``pending``. The audit row
        names the outcome and the model, never a score (spec section 7)."""
        changed = await self._sub_repo.record_judgement(
            submission_id=submission_id, status=status, scores=scores, reason=reason, judged_at=now()
        )
        if changed:
            await audit.emit(
                self._db,
                audit.AuditEvent(
                    action="activity.judged",
                    resource_type="activity_submission",
                    resource_id=submission_id,
                    metadata={"judge_status": status.value, "reason": reason, "model": model},
                ),
            )
        return changed

    async def sweep_stalled_judging(self, *, ttl_seconds: int) -> Sequence[tuple[uuid.UUID, uuid.UUID]]:
        swept_at = now()
        return await self._sub_repo.sweep_stalled_judging(
            cutoff=swept_at - timedelta(seconds=ttl_seconds), reason=JUDGE_TIMEOUT, swept_at=swept_at
        )

    async def get_submission(self, submission_id: uuid.UUID) -> ActivitySubmission | None:
        return await self._sub_repo.get(submission_id)

    async def build_activity_signal(
        self, *, submission_id: uuid.UUID, window_seconds: int = _ROLLING_WINDOW_SECONDS
    ) -> dict[str, Any] | None:
        """Assemble the ``workflow_signal("activity", …)`` payload for a submission
        (R30.12) by re-reading it — used by the validation worker, whose in-memory
        row is the stale ``pending`` one. Reads the authoritative submission plus
        its type (for the matchable ``activity_type_key``) and session (for
        ``subject_user_id``). Returns ``None`` if the submission is gone; the caller
        enqueues best-effort. The route path does not use this — it reuses the
        payload ``submit`` already built from objects in hand.
        """
        submission = await self._sub_repo.get(submission_id)
        if submission is None:
            return None
        activity_type = await self._type_repo.get(submission.activity_type_id)
        session = await self._session_repo.get(submission.session_id)
        return _assemble_activity_signal(
            submission=submission,
            activity_type_key=activity_type.key if activity_type is not None else "",
            activity_type_scope=activity_type.scope.value if activity_type is not None else "",
            subject_user_id=session.subject_user_id if session is not None else None,
            subject_member_group_id=session.subject_member_group_id if session is not None else None,
            # Without the session row an individual submission's subject is its
            # producer, whose kind the row itself still records.
            subject_kind=(
                session.subject_kind
                if session is not None
                else (SubjectKind.GUEST if submission.producer_is_guest else None)
            ),
            same_error_count=await self._same_error_count(submission, window_seconds),
            window_seconds=window_seconds,
        )

    async def _same_error_count(self, submission: ActivitySubmission, window_seconds: int) -> int:
        """Count same-``error_class`` submissions in this session over the recent
        window; ``0`` (no query) when the submission has no ``error_class`` yet
        (still pending, or a valid answer)."""
        if submission.error_class is None:
            return 0
        since = now() - timedelta(seconds=window_seconds)
        return await self._sub_repo.count_recent_same_error(
            session_id=submission.session_id, error_class=submission.error_class, since=since
        )

    async def _resolve_session(
        self,
        *,
        activation: ActivityActivation,
        subject_user_id: uuid.UUID,
        session_id: uuid.UUID | None,
    ) -> ActivitySession:
        """This subject's session for the round being submitted to (0077).

        Keyed on the activation rather than on ``(type, room, subject)``: with the
        old key, a facilitator re-running the same activity in one room had every
        second-round submission land in the still-open first-round session and
        continue its ``attempt_no``, merging two rounds into one history.
        """
        if session_id is not None:
            session = await self._session_repo.get(session_id)
            if (
                session is None
                or session.activation_id != activation.id
                or session.activity_type_id != activation.activity_type_id
                or session.chatroom_id != activation.chatroom_id
                or session.subject_user_id != subject_user_id
                or session.status.value != "open"
            ):
                raise SessionNotFound(str(session_id))
            return session

        existing = await self._session_repo.get_for_activation(
            activation_id=activation.id, subject_user_id=subject_user_id
        )
        if existing is not None:
            return existing
        new_id = await self._session_repo.create_open(
            activity_type_id=activation.activity_type_id,
            chatroom_id=activation.chatroom_id,
            subject_user_id=subject_user_id,
            activation_id=activation.id,
            subject_is_guest=await is_guest_subject(self._db, subject_user_id),
        )
        if new_id is not None:
            opened = await self._session_repo.get(new_id)
            if opened is not None:
                return opened
        winner = await self._session_repo.get_for_activation(
            activation_id=activation.id, subject_user_id=subject_user_id
        )
        if winner is None:  # pragma: no cover — a winner must exist post-conflict
            raise SessionNotFound("could not open or resolve a session")
        return winner

    async def _resolve_group_session(
        self,
        *,
        activation: ActivityActivation,
        member_group_id: uuid.UUID,
        group_kind: GroupKind = GroupKind.MEMBER_GROUP,
    ) -> ActivitySession:
        """This group's session for the round, opening one if none exists.

        The group twin of :meth:`_resolve_session`, minus its ``session_id``
        branch: a group session is never addressed by id from a client, because
        the only way to write into one is an accepted proposal.

        The same lazy-open race handling, backed by
        ``uq_activity_sessions_activation_group`` -- so a group's second round of
        voting continues its attempt sequence instead of starting a new one.
        """
        existing = await self._session_repo.get_for_activation_group(
            activation_id=activation.id, member_group_id=member_group_id
        )
        if existing is not None:
            return existing
        new_id = await self._session_repo.create_open_for_group(
            activity_type_id=activation.activity_type_id,
            chatroom_id=activation.chatroom_id,
            member_group_id=member_group_id,
            activation_id=activation.id,
            group_kind=group_kind,
        )
        if new_id is not None:
            opened = await self._session_repo.get(new_id)
            if opened is not None:
                return opened
        winner = await self._session_repo.get_for_activation_group(
            activation_id=activation.id, member_group_id=member_group_id
        )
        if winner is None:  # pragma: no cover — a winner must exist post-conflict
            raise SessionNotFound("could not open or resolve a group session")
        return winner


def _assemble_activity_signal(
    *,
    submission: ActivitySubmission,
    activity_type_key: str,
    activity_type_scope: str,
    subject_user_id: uuid.UUID | None,
    same_error_count: int,
    window_seconds: int,
    subject_member_group_id: uuid.UUID | None = None,
    subject_kind: SubjectKind | None = None,
) -> dict[str, object]:
    """Build the reactive-rules ``activity`` signal payload (R30.12).

    ``rolling`` is **always present and numeric** — ``same_error_count`` and
    ``latency_ms`` default to ``0`` — even on the pending submit emit, so a
    stateless SEL rule evaluating ``int({{ trigger.rolling.same_error_count }})``
    never dereferences ``None``. ``error_class``/``is_valid`` stay ``None`` while
    pending (they are compared, not coerced, so no crash). All fields derive from
    the authoritative row, never the client.

    ``activity_type_id`` and ``activity_type_scope`` follow the same
    always-present discipline (``""`` when the type row has gone, matching what
    ``activity_type_key`` already does). They exist because ``key`` alone no
    longer identifies one type: a project's usable set may hold its own type and
    an opted-in platform type under the same key ([R30.02]), and a rule matching
    on the key alone fires for both.

    ``subject_kind`` is always present and ``subject_member_group_id`` joins
    ``subject_user_id`` as the polymorphic half ([R30.39]). Without the kind, a
    rule reading ``subject_user_id`` on a group submission would see ``None`` and
    have no way to tell "a group answered" from "the session row is gone" -- and
    the first is now an ordinary event. Since 0098 the kind is the session's
    stored one and can be ``guest``; without a session it is derived as before.
    """
    if subject_kind is None:
        subject_kind = SubjectKind.MEMBER_GROUP if subject_member_group_id is not None else SubjectKind.USER
    return {
        "submission_id": str(submission.id),
        "chatroom_id": str(submission.chatroom_id),
        "activity_type_key": activity_type_key,
        "activity_type_id": str(submission.activity_type_id),
        "activity_type_scope": activity_type_scope,
        "session_id": str(submission.session_id),
        "subject_user_id": str(subject_user_id) if subject_user_id is not None else None,
        "subject_member_group_id": (
            str(subject_member_group_id) if subject_member_group_id is not None else None
        ),
        "subject_kind": subject_kind.value,
        "attempt_no": submission.attempt_no,
        "validation_status": submission.validation_status.value,
        "is_valid": submission.is_valid,
        "error_class": submission.error_class,
        "rolling": {
            "same_error_count": same_error_count,
            "window_seconds": window_seconds,
            "latency_ms": submission.latency_ms if submission.latency_ms is not None else 0,
        },
    }


def _one_line_label(text: str) -> str:
    """A group name, made unable to forge a second line in the room echo.

    The echo is a chat message every participant and every agent reads. A name
    carrying a newline would render as two messages, the second of which nothing
    vouched for -- the same defence ``activity_context_provider._one_line`` makes
    for the context block, and for the same reason.
    """
    return " ".join(text.split())


def _echo_text(
    activity_type: ActivityType,
    attempt_no: int,
    status: ValidationStatus,
    is_valid: bool | None,
    error_class: str | None,
    agent_digest: str | None,
    *,
    subject_label: str | None = None,
) -> str:
    """Neutral for pending; renders the deterministic outcome for in-process.

    ``agent_digest`` is the caller's *already-gated* value (``None`` unless the
    type's ``echo_includes_content`` opts in) — this function does not re-check
    the flag, it just appends what it is given.

    ``subject_label`` names the **group** on a group submission ([R30.08], §5.4
    of the dossier) and is ``None`` for an individual one, whose echo has never
    named anybody. It is the group's teacher-authored name, never a member's:
    the submission is the group's, and attributing it to whoever happened to
    propose it would publish a member's authorship of an answer the group owns.
    Collapsed to one line for the same reason every other value on this surface
    is — a newline here forges a second chat line."""
    where = f"{activity_type.name}"
    if subject_label:
        where = f"{where} for {_one_line_label(subject_label)}"
    if status is ValidationStatus.VALIDATED:
        if is_valid:
            outcome = "valid"
        elif error_class:
            outcome = f"invalid ({error_class})"
        else:
            outcome = "invalid"
        text = f"Submitted attempt #{attempt_no} to {where}: {outcome}."
    else:
        text = f"Submitted attempt #{attempt_no} to {where}."
    if agent_digest:
        text = f"{text}\nContent: {agent_digest}"
    return text


__all__ = ["SubmissionService"]
