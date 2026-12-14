"""A committed game turn as a submission ([R30.54], AC-11).

The payload and its validator, the recording path that skips the echo, the judge and
the wake signal, and the refusal of participant-made submissions to a game type.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.plugins.activity_validators import (
    game_turn_scorer,
    register_first_party_validators,
    validate_game_turn_config,
)
from contexts.activities.application import submission_service as ss
from contexts.activities.application.submission_service import SubmissionService
from contexts.activities.application.validators import registry
from contexts.activities.domain.errors import ValidatorConfigInvalid
from contexts.activities.domain.game import (
    GAME_TURN_PAYLOAD_SCHEMA,
    GAME_TURN_VALIDATOR_ID,
    Move,
    MoveKind,
    build_turn_payload,
    parse_game_config,
    turn_detail,
    turn_payload_errors,
)
from contexts.activities.domain.game.errors import GameSubmissionRefused
from contexts.activities.domain.models import (
    ActivityType,
    ValidationResult,
    ValidationStatus,
    ValidatorKind,
)

_NOW = dt.datetime(2026, 12, 14, tzinfo=dt.UTC)
_CONFIG = {"unit": "component", "min_set_size": 2, "turn_seconds": 60, "lexicon": "fixture"}


@pytest.fixture(autouse=True)
def _validators() -> None:
    register_first_party_validators()


def _play(**over: Any) -> Move:
    base: dict[str, Any] = {
        "kind": MoveKind.PLAY,
        "seat": 1,
        "turn": 4,
        "automatic": False,
        "added": ((3, 4), (7, 8, 9)),
        "removed": ((1, 2),),
        "placed": 5,
    }
    base.update(over)
    return Move(**base)


def _game_type(**over: Any) -> ActivityType:
    base: dict[str, Any] = {
        "id": uuid.uuid4(),
        "project_id": uuid.uuid4(),
        "key": "chinese-rummy",
        "name": "Chinese Rummy",
        "payload_schema": GAME_TURN_PAYLOAD_SCHEMA,
        "validator_kind": ValidatorKind.IN_PROCESS,
        "validator_config": {"validator_id": GAME_TURN_VALIDATOR_ID},
        "retention_days": None,
        "version": 3,
        "created_at": _NOW,
        "game_config": parse_game_config(_CONFIG).to_dict(),
    }
    base.update(over)
    return ActivityType(**base)


class TestPayload:
    def test_a_play_reports_counts_and_no_tile(self) -> None:
        assert build_turn_payload(_play()) == {
            "turn": 4,
            "action": "play",
            "automatic": False,
            "placed": 5,
            "sets_added": 2,
            "sets_removed": 1,
        }

    @pytest.mark.parametrize("kind", [MoveKind.DRAW, MoveKind.PASS])
    def test_a_draw_or_pass_places_nothing(self, kind: MoveKind) -> None:
        payload = build_turn_payload(Move(kind=kind, seat=0, turn=2, automatic=True))
        assert payload["action"] == kind.value
        assert (payload["placed"], payload["sets_added"], payload["sets_removed"]) == (0, 0, 0)

    def test_the_built_payload_always_passes_its_own_check(self) -> None:
        for move in (_play(), Move(MoveKind.DRAW, 0, 1, False), Move(MoveKind.PASS, 2, 9, True)):
            assert turn_payload_errors(build_turn_payload(move)) == []

    def test_the_schema_declares_exactly_the_built_keys(self) -> None:
        assert set(GAME_TURN_PAYLOAD_SCHEMA["properties"]) == set(build_turn_payload(_play()))
        assert set(GAME_TURN_PAYLOAD_SCHEMA["required"]) == set(GAME_TURN_PAYLOAD_SCHEMA["properties"])

    @pytest.mark.parametrize(
        ("mutate", "fragment"),
        [
            (lambda p: p.update(extra=1), "unexpected keys: extra"),
            (lambda p: p.pop("action"), "missing action"),
            (lambda p: p.update(turn=0), "turn"),
            (lambda p: p.update(turn=True), "turn"),
            (lambda p: p.update(turn="1"), "turn"),
            (lambda p: p.update(action="steal"), "action"),
            (lambda p: p.update(automatic=1), "automatic"),
            (lambda p: p.update(placed=-1), "placed"),
            (lambda p: p.update(sets_added=False), "sets_added"),
            (lambda p: p.update(sets_removed=1.5), "sets_removed"),
        ],
    )
    def test_a_malformed_payload_is_named(self, mutate: Any, fragment: str) -> None:
        payload = build_turn_payload(_play())
        mutate(payload)
        assert any(fragment in error for error in turn_payload_errors(payload))

    def test_the_detail_reads_as_a_line_and_carries_counts_only(self) -> None:
        assert (
            turn_detail(build_turn_payload(_play()))
            == "turn 4: play, 5 tiles placed, 2 sets added, 1 sets taken apart"
        )
        assert turn_detail(build_turn_payload(Move(MoveKind.DRAW, 0, 2, True))) == "turn 2: automatic draw"


class TestValidator:
    def test_it_is_registered_by_the_first_party_registration(self) -> None:
        registry.clear_registry()
        assert not registry.is_registered(GAME_TURN_VALIDATOR_ID)
        register_first_party_validators()
        assert registry.is_registered(GAME_TURN_VALIDATOR_ID)

    def test_a_built_payload_is_valid_and_copies_nothing_into_the_scores(self) -> None:
        result = game_turn_scorer(build_turn_payload(_play()), _game_type(), db=None)
        assert result.is_valid is True
        assert result.sub_scores == {}
        assert result.detail == turn_detail(build_turn_payload(_play()))

    def test_a_forged_payload_is_invalid_without_a_detail(self) -> None:
        payload = {**build_turn_payload(_play()), "rack": [1, 2, 3]}
        result = game_turn_scorer(payload, _game_type(), db=None)
        assert result.is_valid is False
        assert result.error_class == "invalid_turn_payload"
        assert result.detail is None

    def test_the_config_takes_no_options(self) -> None:
        validate_game_turn_config({"validator_id": GAME_TURN_VALIDATOR_ID})
        with pytest.raises(ValidatorConfigInvalid):
            validate_game_turn_config({"validator_id": GAME_TURN_VALIDATOR_ID, "min_filled": 1})


def _wired(activity_type: ActivityType) -> tuple[SubmissionService, MagicMock, MagicMock]:
    activation_repo = MagicMock()
    activation_repo.get_active_for_update = AsyncMock(return_value=None)
    svc = SubmissionService(MagicMock(), activation_repo=activation_repo)
    svc._type_repo = MagicMock()
    svc._type_repo.get = AsyncMock(return_value=activity_type)
    svc._optin_repo = MagicMock()
    svc._session_repo = MagicMock()
    svc._session_repo.lock_for_update = AsyncMock(return_value=MagicMock())
    svc._session_repo.set_completed = AsyncMock()
    svc._sub_repo = MagicMock()
    svc._sub_repo.next_attempt_no = AsyncMock(return_value=7)
    svc._sub_repo.insert = AsyncMock(return_value=uuid.uuid4())
    return svc, svc._sub_repo, activation_repo


async def _record(svc: SubmissionService, activity_type: ActivityType, **over: Any) -> uuid.UUID:
    kwargs: dict[str, Any] = {
        "activity_type": activity_type,
        "session_id": uuid.uuid4(),
        "chatroom_id": uuid.uuid4(),
        "producer_user_id": uuid.uuid4(),
        "producer_is_guest": False,
        "payload": build_turn_payload(_play()),
    }
    kwargs.update(over)
    return await svc.record_game_turn(**kwargs)


class TestRecordGameTurn:
    async def test_it_inserts_one_validated_submission_under_the_session(self) -> None:
        activity_type = _game_type()
        svc, sub_repo, _ = _wired(activity_type)
        session_id, producer = uuid.uuid4(), uuid.uuid4()
        await _record(svc, activity_type, session_id=session_id, producer_user_id=producer)
        sub_repo.insert.assert_awaited_once()
        kwargs = sub_repo.insert.await_args.kwargs
        assert kwargs["session_id"] == session_id
        assert kwargs["producer_user_id"] == producer
        assert kwargs["attempt_no"] == 7
        assert kwargs["validation_status"] is ValidationStatus.VALIDATED
        assert kwargs["is_valid"] is True
        assert kwargs["type_version"] == 3
        assert kwargs["agent_digest"] == turn_detail(build_turn_payload(_play()))
        assert kwargs.get("judge_status") is None
        assert kwargs["payload"] == build_turn_payload(_play())

    async def test_it_takes_the_session_lock_before_numbering(self) -> None:
        activity_type = _game_type()
        svc, sub_repo, _ = _wired(activity_type)
        order: list[str] = []

        async def lock(_id: uuid.UUID) -> MagicMock:
            order.append("lock")
            return MagicMock()

        async def number(_id: uuid.UUID) -> int:
            order.append("number")
            return 1

        svc._session_repo.lock_for_update = lock
        sub_repo.next_attempt_no = number
        await _record(svc, activity_type)
        assert order == ["lock", "number"]

    async def test_it_writes_no_echo_and_no_audit_row(self) -> None:
        activity_type = _game_type()
        svc, _, _ = _wired(activity_type)
        with (
            patch.object(ss, "ConversationFacade") as conv,
            patch.object(ss.audit, "emit", new=AsyncMock()) as emit,
        ):
            await _record(svc, activity_type)
        conv.assert_not_called()
        emit.assert_not_awaited()

    async def test_it_retracts_nothing_and_builds_no_wake_signal(self) -> None:
        activity_type = _game_type()
        svc, _, _ = _wired(activity_type)
        with patch.object(ss, "_assemble_activity_signal") as signal:
            await _record(svc, activity_type)
        signal.assert_not_called()
        svc._session_repo.set_completed.assert_not_awaited()

    async def test_a_guest_producer_is_recorded_as_one(self) -> None:
        activity_type = _game_type()
        svc, sub_repo, _ = _wired(activity_type)
        await _record(svc, activity_type, producer_is_guest=True)
        assert sub_repo.insert.await_args.kwargs["producer_is_guest"] is True

    async def test_retention_follows_the_type(self) -> None:
        activity_type = _game_type(retention_days=30)
        svc, sub_repo, _ = _wired(activity_type)
        before = dt.datetime.now(dt.UTC)
        await _record(svc, activity_type)
        retain = sub_repo.insert.await_args.kwargs["retain_until"]
        assert before + dt.timedelta(days=29) < retain < dt.datetime.now(dt.UTC) + dt.timedelta(days=31)

    async def test_no_retention_means_none(self) -> None:
        activity_type = _game_type(retention_days=None)
        svc, sub_repo, _ = _wired(activity_type)
        await _record(svc, activity_type)
        assert sub_repo.insert.await_args.kwargs["retain_until"] is None

    async def test_a_validator_that_raises_still_leaves_an_error_record(self) -> None:
        activity_type = _game_type()
        svc, sub_repo, _ = _wired(activity_type)

        def boom(payload: dict[str, Any], at: ActivityType, *, db: Any) -> ValidationResult:
            raise RuntimeError("scorer bug")

        registry.register_in_process_validator(GAME_TURN_VALIDATOR_ID, boom)
        await _record(svc, activity_type)
        kwargs = sub_repo.insert.await_args.kwargs
        assert kwargs["validation_status"] is ValidationStatus.ERROR
        assert kwargs["is_valid"] is None
        assert kwargs["error_class"] == "validator_error"

    async def test_a_missing_session_is_not_recorded(self) -> None:
        from contexts.activities.domain.errors import SessionNotFound

        activity_type = _game_type()
        svc, sub_repo, _ = _wired(activity_type)
        svc._session_repo.lock_for_update = AsyncMock(return_value=None)
        with pytest.raises(SessionNotFound):
            await _record(svc, activity_type)
        sub_repo.insert.assert_not_awaited()


class TestParticipantsCannotSubmitToAGame:
    async def test_a_participant_submission_to_a_game_type_is_refused(self) -> None:
        activity_type = _game_type()
        svc, sub_repo, activation_repo = _wired(activity_type)
        with (
            patch.object(ss, "resolve_reachable_type", new=AsyncMock(return_value=activity_type)),
            pytest.raises(GameSubmissionRefused),
        ):
            await svc.submit(
                project_id=activity_type.project_id or uuid.uuid4(),
                activity_type_id=activity_type.id,
                chatroom_id=uuid.uuid4(),
                producer_user_id=uuid.uuid4(),
                subject_user_id=uuid.uuid4(),
                caller_user_id=None,
                payload=build_turn_payload(_play()),
                actor_user_id=uuid.uuid4(),
                actor_ip=None,
            )
        sub_repo.insert.assert_not_awaited()
        activation_repo.get_active_for_update.assert_not_awaited()
