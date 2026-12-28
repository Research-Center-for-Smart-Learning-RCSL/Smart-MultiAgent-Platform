"""Research data export builder (R33.10).

Serializes pre-queried submissions, observations and messages into a
de-identified ZIP file (CSV + JSON) and uploads it to MinIO.

Data is received as typed dicts from the worker task, which queries through
the proper facades. This module never imports from another context's
infrastructure layer.

Bundle layout (manifest ``schema_version`` 6,
docs/tasks/2026-11-08-research-data-integrity/spec.md section 5, plus
``alerts.csv`` from docs/tasks/2026-11-09-classroom-agent-collaboration, the
round columns from docs/tasks/2026-11-10-crat-lab-trial-fixes, the game files from
docs/tasks/2026-12-14-chinese-rummy-activity and the deal, penalty and refused-play
columns from docs/tasks/2026-12-20-chinese-rummy-phase2-rules-and-board):
``submissions/<type_key>.csv`` per activity type, ``alerts.csv``, ``analyst_notices.csv``,
``peer_reviews.csv``, ``game_summary.csv``, ``game_moves.csv``, ``game_attempts.csv``,
``observations.json``, ``transcripts.json`` and ``manifest.json``. People, groups, rooms and the
workspace appear only as short codes, never as full ids.
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import re
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final

from contexts.activities.domain.models import FILLED_FIELDS_SUB_SCORE
from contexts.activities.domain.subject_code import (
    group_subject_code,
    room_code,
    round_code,
    subject_code,
    workspace_code,
)
from shared_kernel import audit
from shared_kernel.auth.clients import now
from shared_kernel.storage import export_key, get_minio_client

_EXPORT_PUT_TIMEOUT_SECONDS = 120
SCHEMA_VERSION: Final = 7
# Excel reads a CSV as the system code page unless it starts with a BOM.
_BOM: Final = "\ufeff"
_LEADING_COLUMNS: Final = (
    "subject_code",
    "subject_kind",
    "room_code",
    "round_code",
    "round_started_at",
    "round_brief",
    "type_version",
    "attempt_no",
    "is_valid",
    "error_class",
    "latency_ms",
    "created_at",
)
_SCORE_COLUMNS: Final = ("fluency", "flexibility", "originality", "convergence")
_TRAILING_COLUMNS: Final = (
    "sub_scores_filled",
    "sub_scores_filled_fields",
    "judge_status",
    *_SCORE_COLUMNS,
    "judge_model",
    "payload_json",
    "sub_scores_json",
)
# A cell starting with one of these is a formula to a spreadsheet. Participant
# text reaches these cells, and the files are meant to be opened in Excel.
_FORMULA_PREFIXES: Final = ("=", "+", "-", "@", "\t", "\r")
_UNSAFE_FILE_CHARS: Final = re.compile(r"[^a-z0-9_-]+")
_MANIFEST_NOTES: Final = (
    "People, groups, rooms and the workspace appear only as codes. Free text (answers, "
    "messages, observations) is exported as written and is not scrubbed of names.",
    "A CSV text cell starting with =, +, -, @, a tab or a carriage return is prefixed "
    "with an apostrophe so a spreadsheet does not run it as a formula; strip it before "
    "parsing such a value as a number.",
    "round_code names the activity round (one start to end of the activity) a submission "
    "was answered under, round_started_at is when that round started, and round_brief is "
    "the text shown on the activity panel for it, such as the puzzle. All three are empty "
    "for a submission made before rounds were recorded.",
    "type_version is the activity type's version when the submission was made. It reads "
    "unknown for a submission made before versions were recorded, under a type that had "
    "already been edited.",
    "judge_status is empty for a type without creativity scoring. The four scores and "
    "judge_model are filled only where judge_status is scored. fluency counts the answered "
    "fields; flexibility, originality and convergence are 0 to 4 from the judge model "
    "named in judge_model.",
    "alerts.csv lists observations an analyst agent flagged as alerts, deleted ones "
    "included. first_viewed_at is reported by the room creator's browser when the alert "
    "was shown on an open, visible observer panel or dashboard, so a client that failed "
    "to report leaves it empty; first_action_at is recorded by the server, and only after "
    "the alert was viewed: a release or delete counts as viewing it on the panel. Alerts "
    "recorded before 2026-11-10 may show an action that preceded the view. Latencies are "
    "seconds from raised_at.",
    "analyst_notices.csv lists the private notices an analyst agent sent the room's teacher "
    "agent and the teacher agent's answer. status is answered once a decision exists, "
    "unanswered when none came within 15 minutes, and pending otherwise, as of exported_at. "
    "response_latency_s is seconds from raised_at.",
    "game_summary.csv has one row per Chinese Rummy game and game_moves.csv one row per "
    "committed turn. A subject_code joins a move to the transcript and the submission files. "
    "result is won when every rack was emptied, in_progress while the game still runs and "
    "not_won for every other end; end_reason names which. automatic is true for a turn the "
    "clock took. added_sets and removed_sets show the faces of the sets placed on or taken "
    "from the shared table (a component set joined by +, a word as its characters, sets "
    "separated by /); a draw carries none, and no tile that stayed in a rack appears in "
    "either file. duration_s and finished_at are empty while the game runs.",
    "Since schema 6 a play that broke a rule of the game ends the turn with a penalty draw: "
    "game_moves.csv marks it with penalty true, with action draw, or pass when the pile was "
    "already empty, and game_summary.csv counts it under penalties and under neither draws nor "
    "passes. The submission files record the same turn as an ordinary draw, so count penalties "
    "from game_moves.csv. game_attempts.csv lists every such refused play with the rule broken "
    "(code), the set it was found in (set_index, from 0, empty when the rule concerns the whole "
    "play, as for too many sets taken apart) and the whole table proposed (proposed_sets), which "
    "holds only tiles already on the table or placed from the player's own rack. An attempt and "
    "its penalty move share round_code and turn; n numbers attempts and moves separately. A seat "
    "whose person was erased reads unknown. deal_set and deal name the fixed deal a game was "
    "dealt from, empty for a random deal.",
    "Since schema 7 a game may seat an agent: its subject_kind is agent, its turns are written "
    "to the submission files as the agent's, and it is never counted as a student.",
    "peer_reviews.csv lists every reply a student agent wrote that was held for the teacher "
    "agent's review. draft is what the student agent wrote; revised_text is what was posted "
    "instead when status is modified. status reads expired for a review left pending past its "
    "window as of exported_at, with expire_reason empty when no reason was recorded. attempt "
    "counts reviews including deferrals; decision_latency_s is seconds from held_at.",
)
_PEER_REVIEW_COLUMNS: Final = (
    "room_code",
    "peer_agent_key",
    "teacher_agent_key",
    "draft",
    "held_at",
    "status",
    "attempt",
    "reason",
    "revised_text",
    "expire_reason",
    "decided_at",
    "decision_latency_s",
    "posted",
)
_NOTICE_COLUMNS: Final = (
    "room_code",
    "analyst_agent_key",
    "teacher_agent_key",
    "error_kind",
    "error",
    "suggestion",
    "raised_at",
    "status",
    "decision",
    "reason",
    "responded_at",
    "response_latency_s",
)
_GAME_SUMMARY_COLUMNS: Final = (
    "room_code",
    "round_code",
    "activity_type_key",
    "roster_size",
    "result",
    "end_reason",
    "turns",
    "plays",
    "draws",
    "passes",
    "penalties",
    "rejected_attempts",
    "automatic_turns",
    "tiles_placed",
    "dismantles_used",
    "started_at",
    "finished_at",
    "duration_s",
    "unit",
    "min_set_size",
    "turn_seconds",
    "lexicon_version",
    "deal_set",
    "deal",
    "config_json",
)
_GAME_MOVE_COLUMNS: Final = (
    "room_code",
    "round_code",
    "n",
    "turn",
    "subject_code",
    "subject_kind",
    "seat",
    "action",
    "automatic",
    "penalty",
    "tiles_placed",
    "sets_added",
    "sets_removed",
    "added_sets",
    "removed_sets",
    "created_at",
    "seconds_since_start",
)
_GAME_ATTEMPT_COLUMNS: Final = (
    "room_code",
    "round_code",
    "n",
    "turn",
    "subject_code",
    "subject_kind",
    "seat",
    "code",
    "set_index",
    "proposed_sets",
    "created_at",
    "seconds_since_start",
)
_UNKNOWN_VERSION: Final = "unknown"
_ALERT_COLUMNS: Final = (
    "room_code",
    "agent_key",
    "alert_reason",
    "raised_at",
    "first_viewed_at",
    "first_viewed_via",
    "view_latency_s",
    "first_action_at",
    "first_action_kind",
    "action_latency_s",
    "deleted",
)


@dataclass(frozen=True, slots=True)
class SubmissionRow:
    chatroom_id: uuid.UUID
    subject_user_id: uuid.UUID | None
    subject_member_group_id: uuid.UUID | None
    activity_type_key: str
    attempt_no: int
    is_valid: bool | None
    error_class: str | None
    latency_ms: int | None
    created_at: datetime | None
    payload: dict[str, Any] = field(default_factory=dict)
    sub_scores: dict[str, Any] = field(default_factory=dict)
    subject_kind: str = "user"
    payload_fields: tuple[str, ...] = ()
    activity_type_id: uuid.UUID | None = None
    type_version: int | None = None
    judge_status: str | None = None
    judge_scores: dict[str, Any] | None = None
    activation_id: uuid.UUID | None = None
    round_started_at: datetime | None = None
    round_brief: str | None = None


@dataclass(frozen=True, slots=True)
class ObservationRow:
    chatroom_id: uuid.UUID
    agent_id: uuid.UUID
    content_md: str
    trigger: str
    blocks: list[dict[str, Any]] = field(default_factory=list)
    created_at: datetime | None = None
    released_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class AlertRow:
    chatroom_id: uuid.UUID
    agent_id: uuid.UUID
    alert_reason: str | None
    created_at: datetime | None
    first_viewed_at: datetime | None = None
    first_viewed_via: str | None = None
    first_action_at: datetime | None = None
    first_action_kind: str | None = None
    deleted: bool = False


@dataclass(frozen=True, slots=True)
class NoticeRow:
    chatroom_id: uuid.UUID
    analyst_agent_id: uuid.UUID
    teacher_agent_id: uuid.UUID
    error_kind: str
    error: str
    suggestion: str
    created_at: datetime
    status: str
    decision: str | None = None
    reason: str | None = None
    responded_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class PeerReviewRow:
    chatroom_id: uuid.UUID
    peer_agent_id: uuid.UUID
    teacher_agent_id: uuid.UUID | None
    draft: str
    created_at: datetime
    status: str
    attempt: int
    reason: str | None = None
    revised_text: str | None = None
    expire_reason: str | None = None
    decided_at: datetime | None = None
    posted: bool = False


@dataclass(frozen=True, slots=True)
class GameMoveRow:
    n: int
    seat: int
    turn: int
    kind: str
    automatic: bool
    placed: int
    added: tuple[tuple[str, ...], ...]
    removed: tuple[tuple[str, ...], ...]
    created_at: datetime
    penalty: bool = False
    # Parallel to ``added`` and ``removed`` ("lr", "tb" or None) in a game that judges placement.
    added_structures: tuple[str | None, ...] = ()
    removed_structures: tuple[str | None, ...] = ()


@dataclass(frozen=True, slots=True)
class GameAttemptRow:
    n: int
    seat: int
    turn: int
    code: str
    set_index: int | None
    proposed: tuple[tuple[str, ...], ...]
    created_at: datetime
    proposed_structures: tuple[str | None, ...] = ()


@dataclass(frozen=True, slots=True)
class GameRow:
    chatroom_id: uuid.UUID
    activation_id: uuid.UUID
    activity_type_key: str
    status: str
    end_reason: str | None
    turns: int
    dismantles_used: int
    config: dict[str, Any]
    lexicon_version: str
    created_at: datetime
    finished_at: datetime | None
    #: Indexed by seat number: the subject and its kind (user, guest or agent);
    #: ``None`` for a seat whose person was erased.
    seats: tuple[tuple[uuid.UUID, str] | None, ...]
    moves: tuple[GameMoveRow, ...] = ()
    deal_set: str | None = None
    deal: str | None = None
    attempts: tuple[GameAttemptRow, ...] = ()


@dataclass(frozen=True, slots=True)
class MessageRow:
    chatroom_id: uuid.UUID
    sender_type: str
    sender_id: uuid.UUID | None
    content_md: str
    created_at: datetime | None = None


class ResearchExportBuilder:
    async def build_and_upload(
        self,
        *,
        job_id: uuid.UUID,
        workspace_id: uuid.UUID,
        room_ids: list[uuid.UUID],
        owner_user_id: uuid.UUID,
        submissions: list[SubmissionRow],
        observations: list[ObservationRow],
        messages: list[MessageRow],
        agent_key_map: dict[uuid.UUID, str],
        db: Any,
        created_after: datetime | None = None,
        created_before: datetime | None = None,
        actor_ip: str | None = None,
        alerts: list[AlertRow] | None = None,
        notices: list[NoticeRow] | None = None,
        peer_reviews: list[PeerReviewRow] | None = None,
        games: list[GameRow] | None = None,
    ) -> tuple[str, str]:
        files = self.build_files(
            workspace_id=workspace_id,
            room_count=len(room_ids),
            submissions=submissions,
            observations=observations,
            messages=messages,
            agent_key_map=agent_key_map,
            created_after=created_after,
            created_before=created_before,
            alerts=alerts,
            notices=notices,
            peer_reviews=peer_reviews,
            games=games,
        )
        zip_bytes = self._package_zip(files)

        client = get_minio_client()
        key = export_key(job_id=job_id, filename="research-data.zip")

        try:
            await asyncio.wait_for(
                client.put_object(
                    bucket=client.exports_bucket,
                    key=key,
                    data=zip_bytes,
                    content_type="application/zip",
                ),
                timeout=_EXPORT_PUT_TIMEOUT_SECONDS,
            )
        except TimeoutError as exc:
            raise TimeoutError(
                f"research export MinIO put timed out after {_EXPORT_PUT_TIMEOUT_SECONDS}s (job {job_id})"
            ) from exc

        await audit.emit(
            db,
            audit.AuditEvent(
                action="research_data.exported",
                actor_user_id=owner_user_id,
                actor_ip=actor_ip,
                resource_type="workspace",
                resource_id=workspace_id,
                metadata={
                    "job_id": str(job_id),
                    "room_count": len(room_ids),
                    "submission_count": len(submissions),
                    "observation_count": len(observations),
                    "created_after": (created_after.isoformat() if created_after else None),
                    "created_before": (created_before.isoformat() if created_before else None),
                },
            ),
        )

        return client.exports_bucket, key

    def build_files(
        self,
        *,
        workspace_id: uuid.UUID,
        room_count: int,
        submissions: list[SubmissionRow],
        observations: list[ObservationRow],
        messages: list[MessageRow],
        agent_key_map: dict[uuid.UUID, str],
        created_after: datetime | None = None,
        created_before: datetime | None = None,
        alerts: list[AlertRow] | None = None,
        notices: list[NoticeRow] | None = None,
        peer_reviews: list[PeerReviewRow] | None = None,
        games: list[GameRow] | None = None,
    ) -> dict[str, str]:
        """Every file of the bundle by its path inside the ZIP."""
        alert_rows = alerts or []
        notice_rows = notices or []
        review_rows = peer_reviews or []
        game_rows = games or []
        rooms = _room_codes(
            [r.chatroom_id for r in submissions]
            + [o.chatroom_id for o in observations]
            + [m.chatroom_id for m in messages]
            + [a.chatroom_id for a in alert_rows]
            + [n.chatroom_id for n in notice_rows]
            + [r.chatroom_id for r in review_rows]
            + [g.chatroom_id for g in game_rows]
        )
        csvs = self._build_submission_csvs(submissions, rooms)
        return {
            **{path: content for path, (_, content) in csvs.items()},
            "alerts.csv": self._build_alerts_csv(alert_rows, agent_key_map, rooms),
            "analyst_notices.csv": self._build_notices_csv(notice_rows, agent_key_map, rooms),
            "peer_reviews.csv": self._build_peer_reviews_csv(review_rows, agent_key_map, rooms),
            "game_summary.csv": self._build_game_summary_csv(game_rows, rooms),
            "game_moves.csv": self._build_game_moves_csv(game_rows, rooms),
            "game_attempts.csv": self._build_game_attempts_csv(game_rows, rooms),
            "observations.json": self._build_observations_json(observations, agent_key_map, rooms),
            "transcripts.json": self._build_transcripts_json(messages, agent_key_map, rooms),
            "manifest.json": self._build_manifest(
                workspace_id=workspace_id,
                room_count=room_count,
                created_after=created_after,
                created_before=created_before,
                submission_count=len(submissions),
                observation_count=len(observations),
                alert_count=len(alert_rows),
                notice_count=len(notice_rows),
                peer_review_count=len(review_rows),
                game_count=len(game_rows),
                submission_files=[{"type_key": key, "file": path} for path, (key, _) in csvs.items()],
            ),
        }

    def _build_alerts_csv(
        self, rows: list[AlertRow], agent_key_map: dict[uuid.UUID, str], rooms: dict[uuid.UUID, str]
    ) -> str:
        buf = io.StringIO()
        buf.write(_BOM)
        writer = csv.writer(buf)
        writer.writerow(_ALERT_COLUMNS)
        for row in sorted(rows, key=lambda r: (r.created_at is None, r.created_at)):
            writer.writerow(
                [
                    rooms[row.chatroom_id],
                    _cell(agent_key_map.get(row.agent_id, str(row.agent_id)[:8])),
                    _cell(row.alert_reason),
                    _iso(row.created_at),
                    _iso(row.first_viewed_at),
                    row.first_viewed_via,
                    _seconds_between(row.created_at, row.first_viewed_at),
                    _iso(row.first_action_at),
                    row.first_action_kind,
                    _seconds_between(row.created_at, row.first_action_at),
                    row.deleted,
                ]
            )
        return buf.getvalue()

    def _build_notices_csv(
        self, rows: list[NoticeRow], agent_key_map: dict[uuid.UUID, str], rooms: dict[uuid.UUID, str]
    ) -> str:
        def key(agent_id: uuid.UUID) -> Any:
            return _cell(agent_key_map.get(agent_id, str(agent_id)[:8]))

        buf = io.StringIO()
        buf.write(_BOM)
        writer = csv.writer(buf)
        writer.writerow(_NOTICE_COLUMNS)
        for row in sorted(rows, key=lambda r: r.created_at):
            writer.writerow(
                [
                    rooms[row.chatroom_id],
                    key(row.analyst_agent_id),
                    key(row.teacher_agent_id),
                    row.error_kind,
                    _cell(row.error),
                    _cell(row.suggestion),
                    _iso(row.created_at),
                    row.status,
                    row.decision,
                    _cell(row.reason),
                    _iso(row.responded_at),
                    _seconds_between(row.created_at, row.responded_at),
                ]
            )
        return buf.getvalue()

    def _build_game_summary_csv(self, rows: list[GameRow], rooms: dict[uuid.UUID, str]) -> str:
        buf = io.StringIO()
        buf.write(_BOM)
        writer = csv.writer(buf)
        writer.writerow(_GAME_SUMMARY_COLUMNS)
        for game in sorted(rows, key=lambda g: (g.created_at, str(g.activation_id))):
            kinds = [m.kind for m in game.moves if not m.penalty]
            writer.writerow(
                [
                    rooms[game.chatroom_id],
                    round_code(game.activation_id),
                    _cell(game.activity_type_key),
                    len(game.seats),
                    _game_result(game),
                    game.end_reason,
                    # Committed turns; GameRow.turns is the turn in progress, one more
                    # than were played when the round ended by time or by the facilitator.
                    len(game.moves),
                    kinds.count("play"),
                    kinds.count("draw"),
                    kinds.count("pass"),
                    sum(1 for m in game.moves if m.penalty),
                    len(game.attempts),
                    sum(1 for m in game.moves if m.automatic),
                    sum(m.placed for m in game.moves),
                    game.dismantles_used,
                    _iso(game.created_at),
                    _iso(game.finished_at),
                    _seconds_between(game.created_at, game.finished_at),
                    _cell(game.config.get("unit")),
                    game.config.get("min_set_size"),
                    game.config.get("turn_seconds"),
                    _cell(game.lexicon_version),
                    _cell(game.deal_set),
                    _cell(game.deal),
                    _json(game.config),
                ]
            )
        return buf.getvalue()

    def _build_game_moves_csv(self, rows: list[GameRow], rooms: dict[uuid.UUID, str]) -> str:
        buf = io.StringIO()
        buf.write(_BOM)
        writer = csv.writer(buf)
        writer.writerow(_GAME_MOVE_COLUMNS)
        for game in sorted(rows, key=lambda g: (g.created_at, str(g.activation_id))):
            joiner = "+" if game.config.get("unit") == "component" else ""
            for move in game.moves:
                seat = game.seats[move.seat] if 0 <= move.seat < len(game.seats) else None
                writer.writerow(
                    [
                        rooms[game.chatroom_id],
                        round_code(game.activation_id),
                        move.n,
                        move.turn,
                        *_seat_cells(seat),
                        move.seat,
                        move.kind,
                        move.automatic,
                        move.penalty,
                        move.placed,
                        len(move.added),
                        len(move.removed),
                        _cell(_faces(move.added, joiner, move.added_structures)),
                        _cell(_faces(move.removed, joiner, move.removed_structures)),
                        _iso(move.created_at),
                        _seconds_between(game.created_at, move.created_at),
                    ]
                )
        return buf.getvalue()

    def _build_game_attempts_csv(self, rows: list[GameRow], rooms: dict[uuid.UUID, str]) -> str:
        buf = io.StringIO()
        buf.write(_BOM)
        writer = csv.writer(buf)
        writer.writerow(_GAME_ATTEMPT_COLUMNS)
        for game in sorted(rows, key=lambda g: (g.created_at, str(g.activation_id))):
            joiner = "+" if game.config.get("unit") == "component" else ""
            for attempt in game.attempts:
                seat = game.seats[attempt.seat] if 0 <= attempt.seat < len(game.seats) else None
                writer.writerow(
                    [
                        rooms[game.chatroom_id],
                        round_code(game.activation_id),
                        attempt.n,
                        attempt.turn,
                        *_seat_cells(seat),
                        attempt.seat,
                        _cell(attempt.code),
                        attempt.set_index,
                        _cell(_faces(attempt.proposed, joiner, attempt.proposed_structures)),
                        _iso(attempt.created_at),
                        _seconds_between(game.created_at, attempt.created_at),
                    ]
                )
        return buf.getvalue()

    def _build_peer_reviews_csv(
        self, rows: list[PeerReviewRow], agent_key_map: dict[uuid.UUID, str], rooms: dict[uuid.UUID, str]
    ) -> str:
        def key(agent_id: uuid.UUID | None) -> Any:
            return None if agent_id is None else _cell(agent_key_map.get(agent_id, str(agent_id)[:8]))

        buf = io.StringIO()
        buf.write(_BOM)
        writer = csv.writer(buf)
        writer.writerow(_PEER_REVIEW_COLUMNS)
        for row in sorted(rows, key=lambda r: r.created_at):
            writer.writerow(
                [
                    rooms[row.chatroom_id],
                    key(row.peer_agent_id),
                    key(row.teacher_agent_id),
                    _cell(row.draft),
                    _iso(row.created_at),
                    row.status,
                    row.attempt,
                    _cell(row.reason),
                    _cell(row.revised_text),
                    row.expire_reason,
                    _iso(row.decided_at),
                    _seconds_between(row.created_at, row.decided_at),
                    row.posted,
                ]
            )
        return buf.getvalue()

    # -- Serialization ------------------------------------------------------ #

    def _build_submission_csvs(
        self, rows: list[SubmissionRow], rooms: dict[uuid.UUID, str]
    ) -> dict[str, tuple[str, str]]:
        """One CSV per activity type: ``{path: (type_key, content)}``."""
        by_type: dict[uuid.UUID | str, list[SubmissionRow]] = {}
        for row in rows:
            by_type.setdefault(row.activity_type_id or row.activity_type_key, []).append(row)

        out: dict[str, tuple[str, str]] = {}
        for type_rows in by_type.values():
            type_key = type_rows[0].activity_type_key
            path = _unique_path(type_key, out)
            out[path] = (type_key, self._build_type_csv(type_rows, rooms))
        return out

    def _build_type_csv(self, rows: list[SubmissionRow], rooms: dict[uuid.UUID, str]) -> str:
        fields = _payload_columns(rows)
        buf = io.StringIO()
        buf.write(_BOM)
        writer = csv.writer(buf)
        # Property names are the type author's text, so they are cells like any other.
        writer.writerow([*_LEADING_COLUMNS, *map(_cell, fields), *_TRAILING_COLUMNS])
        for row in rows:
            code, kind = _subject(row)
            filled_fields = row.sub_scores.get(FILLED_FIELDS_SUB_SCORE)
            writer.writerow(
                [
                    _cell(code),
                    kind,
                    rooms[row.chatroom_id],
                    round_code(row.activation_id) if row.activation_id else None,
                    _iso(row.round_started_at),
                    _cell(row.round_brief),
                    _UNKNOWN_VERSION if row.type_version is None else row.type_version,
                    row.attempt_no,
                    row.is_valid,
                    _cell(row.error_class),
                    row.latency_ms,
                    row.created_at.isoformat() if row.created_at else None,
                    *(_cell(_flatten(row.payload.get(name))) for name in fields),
                    # An MCP or webhook validator writes sub_scores, so any value may be text.
                    _cell(row.sub_scores.get("filled")),
                    _cell("; ".join(map(str, filled_fields))) if isinstance(filled_fields, list) else None,
                    *_judge_cells(row),
                    _json(row.payload or {}),
                    _json(row.sub_scores or {}),
                ]
            )
        return buf.getvalue()

    def _build_observations_json(
        self,
        rows: list[ObservationRow],
        agent_key_map: dict[uuid.UUID, str],
        rooms: dict[uuid.UUID, str],
    ) -> str:
        observations = []
        for row in rows:
            observations.append(
                {
                    "room_code": rooms[row.chatroom_id],
                    "agent_key": agent_key_map.get(row.agent_id, str(row.agent_id)[:8]),
                    "blocks": list(row.blocks or []),
                    "content_md": row.content_md,
                    "trigger": row.trigger,
                    "created_at": (row.created_at.isoformat() if row.created_at else None),
                    "released_at": (row.released_at.isoformat() if row.released_at else None),
                }
            )
        return json.dumps(observations, ensure_ascii=False, indent=2, default=str)

    def _build_transcripts_json(
        self,
        rows: list[MessageRow],
        agent_key_map: dict[uuid.UUID, str],
        room_codes: dict[uuid.UUID, str],
    ) -> str:
        rooms: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            sender_type = row.sender_type
            if hasattr(sender_type, "value"):
                sender_type = sender_type.value

            if sender_type == "agent" and row.sender_id:
                identifier, kind = agent_key_map.get(row.sender_id, str(row.sender_id)[:8]), "agent"
            elif sender_type in ("human", "user") and row.sender_id:
                identifier, kind = subject_code(row.sender_id), "user"
            elif sender_type == "guest" and row.sender_id:
                # The guest session id, which the guest's activity sessions hold
                # as their subject: one code joins the transcript to the CSVs.
                identifier, kind = subject_code(row.sender_id), "guest"
            else:
                identifier, kind = sender_type or "system", sender_type or "system"

            rooms.setdefault(room_codes[row.chatroom_id], []).append(
                {
                    "subject_code": identifier,
                    "subject_kind": kind,
                    "sender_type": sender_type,
                    "content_md": row.content_md,
                    "created_at": (row.created_at.isoformat() if row.created_at else None),
                }
            )
        return json.dumps(rooms, ensure_ascii=False, indent=2, default=str)

    def _build_manifest(
        self,
        *,
        workspace_id: uuid.UUID,
        room_count: int,
        created_after: datetime | None,
        created_before: datetime | None,
        submission_count: int,
        observation_count: int,
        submission_files: list[dict[str, str]],
        alert_count: int = 0,
        notice_count: int = 0,
        peer_review_count: int = 0,
        game_count: int = 0,
    ) -> str:
        manifest = {
            "schema_version": SCHEMA_VERSION,
            "workspace_code": workspace_code(workspace_id),
            "room_count": room_count,
            "date_range": {
                "created_after": (created_after.isoformat() if created_after else None),
                "created_before": (created_before.isoformat() if created_before else None),
            },
            "submission_count": submission_count,
            "observation_count": observation_count,
            "alert_count": alert_count,
            "notice_count": notice_count,
            "peer_review_count": peer_review_count,
            "game_count": game_count,
            "submission_files": submission_files,
            "notes": list(_MANIFEST_NOTES),
            "exported_at": now().isoformat(),
        }
        return json.dumps(manifest, ensure_ascii=False, indent=2, default=str)

    def _package_zip(self, files: dict[str, str]) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for path, content in files.items():
                zf.writestr(path, content)
        return buf.getvalue()


def _judge_cells(row: SubmissionRow) -> list[Any]:
    """``judge_status``, the four scores and ``judge_model``.

    Scores are written only for ``scored``: a ``skipped`` or ``error`` row has none,
    and an empty cell must not read as a zero.
    """
    scores = row.judge_scores if row.judge_status == "scored" and row.judge_scores else None
    if scores is None:
        return [row.judge_status, *([None] * len(_SCORE_COLUMNS)), None]
    return [
        row.judge_status,
        *(_score(scores.get(name)) for name in _SCORE_COLUMNS),
        _cell(scores.get("model")),
    ]


def _game_result(game: GameRow) -> str:
    if game.status == "active":
        return "in_progress"
    return "won" if game.end_reason == "all_racks_empty" else "not_won"


def _seat_cells(seat: tuple[uuid.UUID, str] | None) -> tuple[str, str]:
    if seat is None:
        return ("unknown", "unknown")
    return (subject_code(seat[0]), seat[1])


# A placed set is written in IDS form, structure first (⿱刀口), so the export
# says how the tiles were arranged and not only which tiles they were.
_IDS_OPERATORS = {"lr": "⿰", "tb": "⿱"}


def _faces(sets: tuple[tuple[str, ...], ...], joiner: str, structures: tuple[str | None, ...] = ()) -> str:
    def one(index: int, faces: tuple[str, ...]) -> str:
        structure = structures[index] if index < len(structures) else None
        operator = _IDS_OPERATORS.get(structure) if structure else None
        return f"{operator}{''.join(faces)}" if operator else joiner.join(faces)

    return " / ".join(one(i, s) for i, s in enumerate(sets))


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _seconds_between(start: datetime | None, end: datetime | None) -> float | None:
    if start is None or end is None:
        return None
    return round((end - start).total_seconds(), 3)


def _score(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _subject(row: SubmissionRow) -> tuple[str, str]:
    if row.subject_member_group_id:
        return group_subject_code(row.subject_member_group_id), "group"
    if row.subject_user_id:
        return subject_code(row.subject_user_id), row.subject_kind
    return "unknown", "unknown"


def _room_codes(room_ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    """``r:<8>`` per room, suffixed where two rooms of the export share the prefix.

    A shared code would merge two rooms' transcripts under one key.
    """
    by_code: dict[str, list[uuid.UUID]] = {}
    for room_id in sorted(set(room_ids)):
        by_code.setdefault(room_code(room_id), []).append(room_id)
    codes: dict[uuid.UUID, str] = {}
    for code, ids in by_code.items():
        for n, room_id in enumerate(ids, start=1):
            codes[room_id] = code if len(ids) == 1 else f"{code}~{n}"
    return codes


def _payload_columns(rows: list[SubmissionRow]) -> list[str]:
    """The declared properties across the rows, in first-seen order.

    Fixed columns are never repeated: a property that shares a name with one
    stays in ``payload_json`` only.
    """
    reserved = {*_LEADING_COLUMNS, *_TRAILING_COLUMNS}
    seen: dict[str, None] = {}
    for row in rows:
        for name in row.payload_fields:
            if name not in reserved:
                seen.setdefault(name, None)
    return list(seen)


def _unique_path(type_key: str, taken: dict[str, Any]) -> str:
    stem = _UNSAFE_FILE_CHARS.sub("-", type_key.lower()).strip("-") or "type"
    path, n = f"submissions/{stem}.csv", 1
    while path in taken:
        n += 1
        path = f"submissions/{stem}-{n}.csv"
    return path


def _flatten(value: Any) -> Any:
    if isinstance(value, list):
        return "; ".join(v if isinstance(v, str) else _json(v) for v in value)
    if isinstance(value, dict):
        return _json(value)
    return value


def _json(value: Any) -> str:
    # ensure_ascii=False keeps CJK answers readable instead of \u escapes.
    return json.dumps(value, ensure_ascii=False, default=str)


def _cell(value: Any) -> Any:
    if isinstance(value, str) and value.startswith(_FORMULA_PREFIXES):
        return "'" + value
    return value


__all__ = [
    "SCHEMA_VERSION",
    "AlertRow",
    "GameAttemptRow",
    "GameMoveRow",
    "GameRow",
    "MessageRow",
    "NoticeRow",
    "ObservationRow",
    "PeerReviewRow",
    "ResearchExportBuilder",
    "SubmissionRow",
]
