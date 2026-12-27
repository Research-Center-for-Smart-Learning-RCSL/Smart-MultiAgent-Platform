"""Arq task handlers for the conversation context.

Registered in `WorkerSettings.functions`. Each function opens its own DB
session so handlers never share transactions — this matches the shape of
other contexts' worker tasks.

H19 refactor: export serialization, ACL checks, and MinIO upload have been
extracted into ``ChatExportService``. The task is now a thin orchestrator
that calls the service and handles job state transitions.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from io import BytesIO
from typing import Any

from loguru import logger

from contexts.conversation.application import export_service
from contexts.conversation.application.attachment_service import (
    MAX_STORED_EXTRACTED_TEXT_CHARS,
    AttachmentService,
)
from contexts.conversation.domain.models import MessageAttachment, ScanStatus
from shared_kernel.auth.clients import now
from shared_kernel.db.session import get_sessionmaker

_file_scan_warned = False


async def _fetch_attachment_or_none(
    sm: Any, attachment_id: uuid.UUID, *, log_prefix: str
) -> MessageAttachment | None:
    """Shared first phase for attachment worker tasks: open a session, look
    up the row, and log when it's gone (deleted between enqueue and dequeue).
    Shared by ``file_scan_requested`` and ``extract_attachment_text`` so the
    two tasks don't drift independently on this boilerplate."""
    async with sm() as session, session.begin():
        attachment = await AttachmentService(session).get_by_id(attachment_id)
    if attachment is None:
        logger.warning("{}: attachment {} not found", log_prefix, attachment_id)
    return attachment


async def _fetch_object_bytes(minio_path: str) -> bytes:
    """Resolve an attachment's ``minio_path`` ("bucket/key") and fetch its bytes."""
    from shared_kernel.storage.minio_client import get_minio_client

    bucket, key = minio_path.split("/", 1)
    return await get_minio_client().get_object(bucket=bucket, key=key)


async def file_scan_requested(ctx: dict[str, Any], attachment_id: str) -> str:
    """AV scan task (R22.15.07).

    When ``settings.security.file_scan_enabled`` is ``False`` (the default),
    every attachment is auto-approved as CLEAN and a one-time warning is
    logged.  To enable real scanning, set ``SMAP_SEC_FILE_SCAN_ENABLED=true``
    and wire a ClamAV / VirusTotal adapter into this function body:

        1. Fetch the blob from MinIO via the attachment's ``minio_path``.
        2. Submit bytes to the AV engine.
        3. Call ``service.record_scan_result(…, scan_status=ScanStatus.QUARANTINED)``
           if the engine reports a threat; ``CLEAN`` otherwise.
    """
    global _file_scan_warned

    from app.config.settings import get_settings

    if not get_settings().security.file_scan_enabled:
        if not _file_scan_warned:
            logger.warning(
                "File scanning disabled — all attachments auto-approved. "
                "Set SMAP_SEC_FILE_SCAN_ENABLED=true once an AV adapter is wired in."
            )
            _file_scan_warned = True

        aid = uuid.UUID(attachment_id)
        sm = get_sessionmaker()
        async with sm() as session, session.begin():
            service = AttachmentService(session)
            await service.record_scan_result(
                attachment_id=aid,
                scan_status=ScanStatus.CLEAN,
                actor_ip=None,
            )
        _ = ctx
        return "clean"

    from shared_kernel.scanning import ScanError, get_scanner

    scanner = get_scanner()
    if scanner is None:
        raise RuntimeError("file_scan_enabled is True but SMAP_SEC_CLAMAV_HOST is not set")

    settings = get_settings()
    aid = uuid.UUID(attachment_id)
    sm = get_sessionmaker()
    attachment = await _fetch_attachment_or_none(sm, aid, log_prefix="file_scan")
    if attachment is None:
        return "not_found"

    if attachment.size_bytes > settings.security.clamav_max_scan_bytes:
        logger.warning(
            "file_scan: attachment {} skipped — {} bytes exceeds scan limit {}",
            attachment_id,
            attachment.size_bytes,
            settings.security.clamav_max_scan_bytes,
        )
        async with sm() as s2, s2.begin():
            await AttachmentService(s2).record_scan_result(
                attachment_id=aid,
                scan_status=ScanStatus.SKIPPED,
                actor_ip=None,
            )
        return "skipped:too_large"

    data = await _fetch_object_bytes(attachment.minio_path)

    try:
        result = await scanner.scan(data)
    except ScanError:
        logger.exception("file_scan: ClamAV error for attachment {}", attachment_id)
        async with sm() as s2, s2.begin():
            await AttachmentService(s2).record_scan_result(
                attachment_id=aid,
                scan_status=ScanStatus.SKIPPED,
                actor_ip=None,
            )
        raise

    scan_status = ScanStatus.CLEAN if result.clean else ScanStatus.QUARANTINED
    if not result.clean:
        logger.warning(
            "file_scan: attachment {} quarantined — threat={}",
            attachment_id,
            result.threat_name,
        )

    async with sm() as session, session.begin():
        service = AttachmentService(session)
        await service.record_scan_result(
            attachment_id=aid,
            scan_status=scan_status,
            actor_ip=None,
        )
    return scan_status.value


file_scan_requested.max_tries = 3  # type: ignore[attr-defined]


async def extract_attachment_text(ctx: dict[str, Any], attachment_id: str) -> str:
    """Best-effort text extraction for a chat attachment.

    Enqueued alongside the AV scan whenever a human uploads a chat
    attachment (F.5 / bug fix: agents lost grounding in a file's content on
    any turn after the one where it happened to be the room's latest
    message). Extraction is independent of the scan outcome — it only feeds
    the durable-text replay in later turns (transcript.py), never the live
    turn — so a parse failure, unsupported mime, or a since-deleted
    attachment all resolve to a terminal status rather than raising; later
    turns simply see no excerpt and behave exactly as they do today.
    """
    from contexts.conversation.domain.models import AttachmentExtractionStatus
    from shared_kernel.text_extraction.parsers import MIME_TO_PARSER, ParserError

    aid = uuid.UUID(attachment_id)
    sm = get_sessionmaker()
    attachment = await _fetch_attachment_or_none(sm, aid, log_prefix="extract_attachment_text")
    if attachment is None:
        return "not_found"

    mime = (attachment.mime or "").split(";", 1)[0].strip().lower()
    parser = MIME_TO_PARSER.get(mime)
    if parser is None:
        async with sm() as s2, s2.begin():
            await AttachmentService(s2).record_extraction_result(
                attachment_id=aid,
                extraction_status=AttachmentExtractionStatus.UNSUPPORTED,
                extracted_text=None,
            )
        return "unsupported"

    data = await _fetch_object_bytes(attachment.minio_path)

    try:
        text = parser(data)
    except ParserError:
        logger.opt(exception=True).warning("extract_attachment_text: parse failed for {}", attachment_id)
        async with sm() as s2, s2.begin():
            await AttachmentService(s2).record_extraction_result(
                attachment_id=aid,
                extraction_status=AttachmentExtractionStatus.FAILED,
                extracted_text=None,
            )
        return "failed"

    clipped = text[:MAX_STORED_EXTRACTED_TEXT_CHARS] if text and text.strip() else None
    # A parser that ran cleanly but found nothing (e.g. a blank .txt) is a
    # distinct outcome from "we have no parser for this mime" — EMPTY says
    # "we tried, there's nothing to replay" rather than conflating the two.
    status = AttachmentExtractionStatus.EXTRACTED if clipped else AttachmentExtractionStatus.EMPTY
    async with sm() as s3, s3.begin():
        await AttachmentService(s3).record_extraction_result(
            attachment_id=aid,
            extraction_status=status,
            extracted_text=clipped,
        )
    return status.value


extract_attachment_text.max_tries = 3  # type: ignore[attr-defined]


# Registered with `max_tries=1` (`app.workers.main`) because a re-run would
# deliver a second archive and a second `message.exported` audit row. The
# export slot's staleness is derived from the same constant.
CHAT_EXPORT_TIMEOUT_S = export_service.CHAT_EXPORT_TIMEOUT_S


async def chat_export(
    ctx: dict[str, Any],
    job_id: str,
    chatroom_id: str,
    owner_user_id: str,
) -> str:
    """Write the export (transcript, or a ZIP with attachments) to the `exports` bucket.

    Job state transitions are managed here; the actual export build and
    upload is delegated to ``ChatExportService.build_and_upload_export``.
    """
    from contexts.conversation.application.chat_export_service import ChatExportService

    jid = uuid.UUID(job_id)
    rid = uuid.UUID(chatroom_id)
    oid = uuid.UUID(owner_user_id)

    # Defence-in-depth: don't trust the enqueued args. Verify the job state
    # in Redis matches what the API stored.
    state = await export_service.get(jid)
    if state is None:
        raise PermissionError(f"export job {jid} has no state record")
    if state.chatroom_id != rid or state.owner_user_id != oid:
        await export_service.mark_failed(
            job_id=jid,
            error="job parameters do not match stored state",
        )
        raise PermissionError(
            f"export job {jid} args mismatch stored state",
        )

    await export_service.mark_running(jid)
    try:
        sm = get_sessionmaker()
        # No outer transaction: the service runs its reads and its audit row in
        # separate transactions, and holds no connection while it packages.
        async with sm() as session:
            enqueued = ctx.get("enqueue_time")
            if hasattr(enqueued, "isoformat"):
                exported_at = enqueued.isoformat()  # type: ignore[union-attr]
            else:
                exported_at = str(enqueued) if enqueued else None
            svc = ChatExportService(session)
            bucket, key = await svc.build_and_upload_export(
                job_id=jid,
                chatroom_id=rid,
                owner_user_id=oid,
                exported_at=exported_at,
                export_format=state.export_format,
                created_after=state.created_after,
                created_before=state.created_before,
                recorded_sender_scope=state.sender_scope,
                include_attachments=state.include_attachments,
            )
        await export_service.mark_ready(
            job_id=jid,
            bucket=bucket,
            object_key=key,
        )
    except asyncio.CancelledError:
        # arq enforces the job timeout by cancelling, and CancelledError is not
        # an Exception: without this the job read `running` until its record
        # expired. Shielded so the write lands; re-raised to keep arq's
        # cancellation contract.
        logger.bind(event="chat_export_cancelled", job_id=str(jid)).warning("export timed out")
        await asyncio.shield(export_service.mark_failed(job_id=jid, error="timed out"))
        raise
    except Exception as exc:  # pragma: no cover — operator-visible
        logger.bind(event="chat_export_failed", job_id=str(jid)).exception(
            "export failed",
            exc_info=exc,
        )
        await export_service.mark_failed(job_id=jid, error=str(exc))
        raise
    return "ok"


async def compact_chatroom(ctx: dict[str, Any], chatroom_id: str) -> str:
    """Run the forced compaction requested by POST /compact (G.10).

    The endpoint arms a one-shot ``compact:pending:{room}`` epoch *and* enqueues
    this job, so compaction happens promptly even if no agent turn fires within
    the arming's 1-hour TTL.

    Compaction is **per-agent**, not room-level: ``context_mode`` is an Agent
    field and a summary applies only to its producer's model-facing view
    (R9.09), so a room-level ``/compact`` runs a pass for every bound
    ``context_mode=compact`` agent, each folding its own view via its own key
    group. Each agent claims the epoch once, so a racing turn that already
    compacted for one agent makes that agent's pass here a cheap no-op without
    suppressing the others.

    Moved here from orchestration.py (M19) — compaction is a conversation
    context concern.
    """
    from app.config.settings import get_settings
    from contexts.agents.application.runtime.turn_engine import TurnEngine
    from contexts.agents.interfaces.facade import AgentsFacade
    from contexts.conversation.infrastructure.repositories import (
        ChatroomAgentRepository,
        ChatroomRepository,
    )
    from shared_kernel.db.session import async_session

    rid = uuid.UUID(chatroom_id)
    async with async_session() as db:
        room = await ChatroomRepository(db).get(rid)
        if room is None:
            logger.bind(room_id=chatroom_id).info("compact skipped: room gone")
            return "skipped:room_gone"
        bindings = await ChatroomAgentRepository(db).list(rid)
        if not bindings:
            logger.bind(room_id=chatroom_id).info("compact skipped: no bound agents")
            return "skipped:no_agents"
        agents_facade = AgentsFacade(db)
        targets = []
        for binding in bindings:
            agent = await agents_facade.get_agent(binding.agent_id)
            if agent is not None and agent.context_mode.value == "compact":
                targets.append(binding.agent_id)
        if not targets:
            # A room-level action that cannot do anything must say so rather
            # than report success: nothing in the room is configured to compact.
            logger.bind(room_id=chatroom_id).warning("compact skipped: no compact-mode agents bound")
            return "skipped:no_compact_agents"
        settings = get_settings()
        engine = TurnEngine(
            db,
            qdrant_url=settings.qdrant.url,
            qdrant_api_key=settings.qdrant.api_key,
            bge_reranker_url=settings.knowledge.bge_reranker_url,
        )
        ran = 0
        for agent_id in targets:
            # No early return: every compact-mode agent has its own view to
            # fold, and one agent's failure must not deny the others theirs.
            if await engine.run_compaction(agent_id=agent_id, chatroom_id=rid):
                ran += 1
                logger.bind(room_id=chatroom_id, agent_id=str(agent_id)).info("compact pass run")
        return "completed" if ran else "failed"


def _in_range(at: datetime | None, after: datetime | None, before: datetime | None) -> bool:
    """The export's date window, applied the way the other row queries apply it."""
    if at is None:
        return after is None and before is None
    return (after is None or at >= after) and (before is None or at < before)


async def research_data_export(
    ctx: dict[str, Any],
    job_id: str,
    workspace_id: str,
    owner_user_id: str,
) -> str:
    """Build a de-identified research data ZIP and upload to MinIO (R33.10).

    Registered with ``max_tries=1`` and runs only from ``queued``: a second run
    would upload a second bundle and write a second audit row.
    """
    from contexts.activities.interfaces.facade import ActivitiesFacade
    from contexts.agents.interfaces.facade import AgentsFacade
    from contexts.conversation.application import research_export_access, research_export_service
    from contexts.conversation.application.research_export_builder import (
        AlertRow,
        GameAttemptRow,
        GameMoveRow,
        GameRow,
        MessageRow,
        NoticeRow,
        ObservationRow,
        PeerReviewRow,
        ResearchExportBuilder,
        SubmissionRow,
    )
    from contexts.conversation.interfaces.facade import ConversationFacade
    from contexts.notification.domain.models import NotificationKind
    from contexts.notification.interfaces.facade import NotificationFacade

    jid = uuid.UUID(job_id)
    wid = uuid.UUID(workspace_id)
    oid = uuid.UUID(owner_user_id)

    state = await research_export_service.get(jid)
    if state is None:
        raise PermissionError(f"research export job {jid} has no state record")
    if state.workspace_id != wid or state.owner_user_id != oid:
        await research_export_service.mark_failed(
            job_id=jid,
            error="job parameters do not match stored state",
        )
        raise PermissionError(f"research export job {jid} args mismatch stored state")
    sm = get_sessionmaker()
    try:
        if not await research_export_service.mark_running(jid):
            logger.bind(
                event="research_data_export_skipped", job_id=str(jid), status=state.status.value
            ).warning("research export job is not queued; not running it again")
            return "skipped:not_queued"
        # Taken before the upload, so the archive is no older than this.
        upload_started_at = now()
        async with sm() as session, session.begin():
            if not await research_export_access.still_entitled(session, workspace_id=wid, user_id=oid):
                await research_export_service.mark_failed(job_id=jid, error="export authority revoked")
                return "failed:forbidden"
            conv_facade = ConversationFacade(session)
            room_ids = await conv_facade.list_chatroom_ids_for_workspace(wid)
            if not room_ids:
                await research_export_service.mark_failed(job_id=jid, error="no rooms in workspace")
                return "failed:no_rooms"

            raw_subs = await ActivitiesFacade(session).list_submissions_for_research_export(
                chatroom_ids=room_ids,
                created_after=state.created_after,
                created_before=state.created_before,
            )
            submissions = [
                SubmissionRow(
                    chatroom_id=s.chatroom_id,
                    subject_user_id=s.subject_user_id,
                    subject_member_group_id=s.subject_member_group_id,
                    activity_type_key=s.activity_type_key,
                    attempt_no=s.attempt_no,
                    is_valid=s.is_valid,
                    error_class=s.error_class,
                    latency_ms=s.latency_ms,
                    created_at=s.created_at,
                    payload=s.payload,
                    sub_scores=s.sub_scores,
                    subject_kind=s.subject_kind,
                    payload_fields=s.payload_fields,
                    activity_type_id=s.activity_type_id,
                    type_version=s.type_version,
                    judge_status=s.judge_status,
                    judge_scores=s.judge_scores,
                    activation_id=s.activation_id,
                    round_started_at=s.round_started_at,
                    round_brief=s.round_brief,
                )
                for s in raw_subs
            ]

            raw_obs = await conv_facade.list_observations_for_rooms(
                chatroom_ids=room_ids,
                created_after=state.created_after,
                created_before=state.created_before,
            )
            observations = [
                ObservationRow(
                    chatroom_id=o.chatroom_id,
                    agent_id=o.agent_id,
                    content_md=o.content_md,
                    trigger=o.trigger,
                    blocks=o.blocks,
                    created_at=o.created_at,
                    released_at=o.released_at,
                )
                for o in raw_obs
            ]

            raw_msgs = await conv_facade.list_messages_for_rooms(
                chatroom_ids=room_ids,
                created_after=state.created_after,
                created_before=state.created_before,
            )
            messages = [
                MessageRow(
                    chatroom_id=m.chatroom_id,
                    sender_type=m.sender_type.value if hasattr(m.sender_type, "value") else m.sender_type,
                    sender_id=m.sender_id,
                    content_md=m.content_md,
                    created_at=m.created_at,
                )
                for m in raw_msgs
            ]

            raw_alerts = await conv_facade.list_alerts_for_rooms(chatroom_ids=room_ids, include_deleted=True)
            alerts = [
                AlertRow(
                    chatroom_id=a.chatroom_id,
                    agent_id=a.agent_id,
                    alert_reason=a.alert_reason,
                    created_at=a.created_at,
                    first_viewed_at=a.first_viewed_at,
                    first_viewed_via=a.first_viewed_via.value if a.first_viewed_via else None,
                    first_action_at=a.first_action_at,
                    first_action_kind=a.first_action_kind.value if a.first_action_kind else None,
                    deleted=a.deleted_at is not None,
                )
                for a in raw_alerts
                if _in_range(a.created_at, state.created_after, state.created_before)
            ]

            exported_at = datetime.now(UTC)
            notices = [
                NoticeRow(
                    chatroom_id=n.chatroom_id,
                    analyst_agent_id=n.analyst_agent_id,
                    teacher_agent_id=n.teacher_agent_id,
                    error_kind=n.error_kind.value,
                    error=n.error,
                    suggestion=n.suggestion,
                    created_at=n.created_at,
                    status=n.status_at(exported_at).value,
                    decision=n.decision.value if n.decision else None,
                    reason=n.reason,
                    responded_at=n.responded_at,
                )
                for n in await conv_facade.list_notices_for_rooms(
                    chatroom_ids=room_ids,
                    created_after=state.created_after,
                    created_before=state.created_before,
                )
            ]

            peer_reviews = [
                PeerReviewRow(
                    chatroom_id=r.chatroom_id,
                    peer_agent_id=r.peer_agent_id,
                    teacher_agent_id=r.teacher_agent_id,
                    draft=r.draft,
                    created_at=r.created_at,
                    status=r.status_at(exported_at).value,
                    attempt=r.attempt,
                    reason=r.reason,
                    revised_text=r.revised_text,
                    expire_reason=r.expire_reason.value if r.expire_reason else None,
                    decided_at=r.decided_at,
                    posted=r.posted_message_id is not None,
                )
                for r in await conv_facade.list_peer_reviews_for_rooms(
                    chatroom_ids=room_ids,
                    created_after=state.created_after,
                    created_before=state.created_before,
                )
            ]

            games = [
                GameRow(
                    chatroom_id=g.chatroom_id,
                    activation_id=g.activation_id,
                    activity_type_key=g.activity_type_key,
                    status=g.status,
                    end_reason=g.end_reason,
                    turns=g.turns,
                    dismantles_used=g.dismantles_used,
                    config=g.config,
                    lexicon_version=g.lexicon_version,
                    created_at=g.created_at,
                    finished_at=g.finished_at,
                    seats=g.seats,
                    moves=tuple(
                        GameMoveRow(
                            n=m.n,
                            seat=m.seat,
                            turn=m.turn,
                            kind=m.kind,
                            automatic=m.automatic,
                            placed=m.placed,
                            added=m.added,
                            removed=m.removed,
                            created_at=m.created_at,
                            penalty=m.penalty,
                            added_structures=m.added_structures,
                            removed_structures=m.removed_structures,
                        )
                        for m in g.moves
                    ),
                    deal_set=g.deal_set,
                    deal=g.deal,
                    attempts=tuple(
                        GameAttemptRow(
                            n=a.n,
                            seat=a.seat,
                            turn=a.turn,
                            code=a.code,
                            set_index=a.set_index,
                            proposed=a.proposed,
                            created_at=a.created_at,
                            proposed_structures=a.proposed_structures,
                        )
                        for a in g.attempts
                    ),
                )
                for g in await ActivitiesFacade(session).list_games_for_research_export(
                    chatroom_ids=room_ids,
                    created_after=state.created_after,
                    created_before=state.created_before,
                )
            ]

            agent_ids: set[uuid.UUID] = set()
            for n in notices:
                agent_ids.update((n.analyst_agent_id, n.teacher_agent_id))
            for r in peer_reviews:
                agent_ids.add(r.peer_agent_id)
                if r.teacher_agent_id is not None:
                    agent_ids.add(r.teacher_agent_id)
            for o in observations:
                agent_ids.add(o.agent_id)
            for a in alerts:
                agent_ids.add(a.agent_id)
            for m in messages:
                if m.sender_type == "agent" and m.sender_id:
                    agent_ids.add(m.sender_id)

            agent_key_map = await AgentsFacade(session).agent_names(list(agent_ids)) if agent_ids else {}

            builder = ResearchExportBuilder()
            bucket, key = await builder.build_and_upload(
                job_id=jid,
                workspace_id=wid,
                room_ids=room_ids,
                owner_user_id=oid,
                submissions=submissions,
                observations=observations,
                messages=messages,
                agent_key_map=agent_key_map,
                db=session,
                created_after=state.created_after,
                created_before=state.created_before,
                actor_ip=state.actor_ip,
                alerts=alerts,
                notices=notices,
                peer_reviews=peer_reviews,
                games=games,
            )

        if not await research_export_service.mark_ready(
            job_id=jid, bucket=bucket, object_key=key, upload_started_at=upload_started_at
        ):
            # Taken over as abandoned, or built past the archive's lifetime: the
            # record already says failed, and there is nothing to announce.
            return "failed:not_ready"
    except asyncio.CancelledError:
        # arq enforces the job timeout by cancelling, and CancelledError is not
        # an Exception. Shielded so the write lands; re-raised to keep arq's
        # cancellation contract.
        logger.bind(event="research_data_export_cancelled", job_id=str(jid)).warning("export timed out")
        await asyncio.shield(research_export_service.mark_failed(job_id=jid, error="timed out"))
        raise
    except Exception as exc:
        logger.bind(event="research_data_export_failed", job_id=str(jid)).exception(
            "research data export failed",
            exc_info=exc,
        )
        await research_export_service.mark_failed(job_id=jid, error=str(exc))
        raise

    # The export is ready whether or not the notice is delivered: the dashboard
    # re-opens it from the latest-job lookup (audit 2026-10-05 F-12).
    try:
        async with sm() as session, session.begin():
            await NotificationFacade(session).send(
                user_id=oid,
                kind=NotificationKind.EXPORT_READY,
                title="Research data export ready",
                metadata={"export": "research", "job_id": str(jid), "workspace_id": str(wid)},
                dedup_key=f"research_export:{jid}",
            )
    except Exception as exc:
        logger.bind(event="research_data_export_notify_failed", job_id=str(jid)).warning(
            "research export ready notification failed", exc_info=exc
        )
    return "ok"


_ = BytesIO  # reserved for future streaming path

__all__ = [
    "chat_export",
    "compact_chatroom",
    "extract_attachment_text",
    "file_scan_requested",
    "research_data_export",
]
