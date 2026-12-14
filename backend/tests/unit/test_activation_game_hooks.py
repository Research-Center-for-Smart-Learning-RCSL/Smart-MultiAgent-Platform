"""Starting and ending a round drive its game ([R30.50], [R30.55]).

AC-4 and AC-5 of docs/tasks/2026-12-14-chinese-rummy-activity: the activation
service decides when a game is dealt and when it stops, and a worksheet type must
never reach the game service at all.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from contexts.activities.application import activation_service
from contexts.activities.application.activation_service import ActivationService
from contexts.activities.domain.game.errors import LexiconUnavailable
from contexts.activities.domain.models import (
    ActivationNotice,
    ActivationStatus,
    ActivityActivation,
    ActivityType,
    ValidatorKind,
)

_NOW = dt.datetime(2026, 12, 14, tzinfo=dt.UTC)
_GAME_CONFIG: dict[str, Any] = {
    "unit": "component",
    "min_set_size": 3,
    "turn_seconds": 90,
    "lexicon": "parts",
}


def _type(project_id: uuid.UUID, type_id: uuid.UUID, *, game: bool) -> ActivityType:
    return ActivityType(
        id=type_id,
        project_id=project_id,
        key="rummy" if game else "quiz",
        name="Rummy" if game else "Quiz",
        payload_schema={},
        validator_kind=ValidatorKind.IN_PROCESS,
        validator_config={"validator_id": "quiz"},
        retention_days=None,
        version=1,
        created_at=_NOW,
        game_config=_GAME_CONFIG if game else None,
    )


def _activation(room_id: uuid.UUID, type_id: uuid.UUID) -> ActivityActivation:
    return ActivityActivation(
        id=uuid.uuid4(),
        chatroom_id=room_id,
        activity_type_id=type_id,
        started_by_user_id=uuid.uuid4(),
        status=ActivationStatus.ACTIVE,
        created_at=_NOW,
    )


def _service(repo: MagicMock, type_repo: MagicMock, games: MagicMock) -> ActivationService:
    async def _write(**kw: Any) -> ActivationNotice:
        return ActivationNotice(message_id=uuid.uuid4(), chatroom_id=kw["chatroom_id"], created_at=_NOW)

    svc = ActivationService(
        MagicMock(),
        activation_repo=repo,
        type_repo=type_repo,
        time_limits=MagicMock(for_room=AsyncMock(return_value={})),
        session_repo=MagicMock(close_open_for_activation=AsyncMock(return_value=0)),
        proposal_repo=MagicMock(expire_open_for_activation=AsyncMock(return_value=[])),
        games=games,
    )
    svc._policy._repo = MagicMock()
    svc._policy._repo.get_platform = AsyncMock(return_value=None)
    svc._notices = MagicMock(write=AsyncMock(side_effect=_write))
    return svc


def _games() -> MagicMock:
    return MagicMock(start_for_activation=AsyncMock(), finish_for_activation=AsyncMock(return_value=True))


async def _start(
    svc: ActivationService, project_id: uuid.UUID, room_id: uuid.UUID, type_id: uuid.UUID
) -> None:
    with patch.object(activation_service.audit, "emit", new=AsyncMock()):
        await svc.start(
            project_id=project_id,
            chatroom_id=room_id,
            activity_type_id=type_id,
            started_by_user_id=uuid.uuid4(),
            actor_ip=None,
        )


async def _end(svc: ActivationService, room_id: uuid.UUID, activation_id: uuid.UUID) -> Any:
    with patch.object(activation_service.audit, "emit", new=AsyncMock()):
        return await svc.end(
            chatroom_id=room_id, activation_id=activation_id, actor_user_id=uuid.uuid4(), actor_ip=None
        )


class TestStart:
    async def test_a_game_type_deals_a_game_for_the_new_round(self) -> None:
        project_id, room_id, type_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        activation = _activation(room_id, type_id)
        repo = MagicMock(
            create_active=AsyncMock(return_value=activation.id), get=AsyncMock(return_value=activation)
        )
        games = _games()
        svc = _service(
            repo, MagicMock(get=AsyncMock(return_value=_type(project_id, type_id, game=True))), games
        )
        await _start(svc, project_id, room_id, type_id)
        games.start_for_activation.assert_awaited_once()
        kwargs = games.start_for_activation.await_args.kwargs
        assert kwargs["activation"] is activation
        assert kwargs["activity_type"].is_game

    async def test_a_worksheet_type_never_reaches_the_game_service(self) -> None:
        project_id, room_id, type_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        activation = _activation(room_id, type_id)
        repo = MagicMock(
            create_active=AsyncMock(return_value=activation.id), get=AsyncMock(return_value=activation)
        )
        games = _games()
        svc = _service(
            repo, MagicMock(get=AsyncMock(return_value=_type(project_id, type_id, game=False))), games
        )
        await _start(svc, project_id, room_id, type_id)
        games.start_for_activation.assert_not_awaited()

    async def test_a_game_that_cannot_be_dealt_fails_the_start_before_any_notice(self) -> None:
        project_id, room_id, type_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        activation = _activation(room_id, type_id)
        repo = MagicMock(
            create_active=AsyncMock(return_value=activation.id), get=AsyncMock(return_value=activation)
        )
        games = _games()
        games.start_for_activation.side_effect = LexiconUnavailable("no lexicon directory")
        svc = _service(
            repo, MagicMock(get=AsyncMock(return_value=_type(project_id, type_id, game=True))), games
        )
        with pytest.raises(LexiconUnavailable):
            await _start(svc, project_id, room_id, type_id)
        svc._notices.write.assert_not_awaited()

    async def test_a_game_start_runs_in_a_savepoint_and_a_worksheet_start_does_not(self) -> None:
        """A delegated start reports the failure to the model and lets the turn commit,
        so the undo has to be the start's own, not the request's rollback."""
        project_id, room_id, type_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        activation = _activation(room_id, type_id)
        seen: dict[bool, int] = {}
        for game in (True, False):
            repo = MagicMock(
                create_active=AsyncMock(return_value=activation.id), get=AsyncMock(return_value=activation)
            )
            svc = _service(
                repo, MagicMock(get=AsyncMock(return_value=_type(project_id, type_id, game=game))), _games()
            )
            await _start(svc, project_id, room_id, type_id)
            seen[game] = svc._db.begin_nested.call_count
        assert seen == {True: 1, False: 0}

    async def test_joining_a_round_already_running_deals_no_second_game(self) -> None:
        project_id, room_id, type_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        running = _activation(room_id, type_id)
        repo = MagicMock(
            create_active=AsyncMock(return_value=None), get_active=AsyncMock(return_value=running)
        )
        games = _games()
        svc = _service(
            repo, MagicMock(get=AsyncMock(return_value=_type(project_id, type_id, game=True))), games
        )
        await _start(svc, project_id, room_id, type_id)
        games.start_for_activation.assert_not_awaited()


class TestEnd:
    async def test_ending_a_game_round_finishes_its_game(self) -> None:
        project_id, room_id, type_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        activation = _activation(room_id, type_id)
        repo = MagicMock(get=AsyncMock(return_value=activation), end=AsyncMock(return_value=True))
        games = _games()
        svc = _service(
            repo, MagicMock(get=AsyncMock(return_value=_type(project_id, type_id, game=True))), games
        )
        result = await _end(svc, room_id, activation.id)
        assert result.transitioned is True
        games.finish_for_activation.assert_awaited_once_with(activation.id)

    async def test_ending_a_worksheet_round_leaves_the_game_service_alone(self) -> None:
        project_id, room_id, type_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        activation = _activation(room_id, type_id)
        repo = MagicMock(get=AsyncMock(return_value=activation), end=AsyncMock(return_value=True))
        games = _games()
        svc = _service(
            repo, MagicMock(get=AsyncMock(return_value=_type(project_id, type_id, game=False))), games
        )
        await _end(svc, room_id, activation.id)
        games.finish_for_activation.assert_not_awaited()

    async def test_a_type_deleted_under_the_round_still_has_its_game_finished(self) -> None:
        room_id, type_id = uuid.uuid4(), uuid.uuid4()
        activation = _activation(room_id, type_id)
        repo = MagicMock(get=AsyncMock(return_value=activation), end=AsyncMock(return_value=True))
        games = _games()
        svc = _service(repo, MagicMock(get=AsyncMock(return_value=None)), games)
        await _end(svc, room_id, activation.id)
        games.finish_for_activation.assert_awaited_once_with(activation.id)

    async def test_a_second_end_does_not_finish_the_game_again(self) -> None:
        project_id, room_id, type_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        activation = _activation(room_id, type_id)
        repo = MagicMock(get=AsyncMock(return_value=activation), end=AsyncMock(return_value=False))
        games = _games()
        svc = _service(
            repo, MagicMock(get=AsyncMock(return_value=_type(project_id, type_id, game=True))), games
        )
        result = await _end(svc, room_id, activation.id)
        assert result.transitioned is False
        games.finish_for_activation.assert_not_awaited()
