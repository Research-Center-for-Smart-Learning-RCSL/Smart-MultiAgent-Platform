"""`game_config` at registration and at edit ([R30.50]).

AC-4 of docs/tasks/2026-12-14-chinese-rummy-activity. It is a behavioural
definition field like ``group_config``: an edit bumps the version and is refused
while a round of the type is live. DB mocked, in the style of
``test_activity_type_group_config``.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from contexts.activities.application.type_service import ActivityTypeService
from contexts.activities.domain.errors import ActivityTypeActive
from contexts.activities.domain.game.errors import GameConfigInvalid
from contexts.activities.domain.models import (
    ActivationStatus,
    ActivityActivation,
    ActivityType,
    Keep,
    ValidatorKind,
)

_NOW = dt.datetime(2026, 12, 14, tzinfo=dt.UTC)
_SCHEMA = {"type": "object", "properties": {"turn": {"type": "integer"}}}
_AUDIT = "contexts.activities.application.type_service.audit.emit"
_CONFIG: dict[str, Any] = {"unit": "component", "min_set_size": 3, "turn_seconds": 90, "lexicon": "parts"}
_STORED: dict[str, Any] = {
    "unit": "component",
    "min_set_size": 3,
    "max_dismantles": None,
    "turn_seconds": 90,
    "rack_size": 8,
    "pile_size": 6,
    "lexicon": "parts",
}


def _make_type(**over: Any) -> ActivityType:
    base: dict[str, Any] = {
        "id": uuid.uuid4(),
        "project_id": uuid.uuid4(),
        "key": "chinese-rummy",
        "name": "Chinese Rummy",
        "payload_schema": _SCHEMA,
        "validator_kind": ValidatorKind.WEBHOOK,
        "validator_config": {"url": "https://example.test/score"},
        "retention_days": None,
        "version": 1,
        "created_at": _NOW,
    }
    base.update(over)
    return ActivityType(**base)


def _active(type_id: uuid.UUID) -> ActivityActivation:
    return ActivityActivation(
        id=uuid.uuid4(),
        chatroom_id=uuid.uuid4(),
        activity_type_id=type_id,
        started_by_user_id=uuid.uuid4(),
        status=ActivationStatus.ACTIVE,
        created_at=_NOW,
    )


def _wire(existing: ActivityType | None, *, active: list[ActivityActivation] | None = None) -> Any:
    svc = ActivityTypeService(MagicMock())
    svc._repo = MagicMock()  # type: ignore[assignment]
    reloaded = _make_type(id=existing.id, project_id=existing.project_id) if existing else None
    svc._repo.get = AsyncMock(side_effect=[existing, reloaded])
    svc._repo.update = AsyncMock(return_value=True)
    svc._repo.create = AsyncMock(return_value=uuid.uuid4())
    svc._repo.list_platform_by_keys = AsyncMock(return_value=[])
    svc._activation_repo = MagicMock()  # type: ignore[assignment]
    svc._activation_repo.list_active_for_type = AsyncMock(return_value=active or [])
    svc._policy._repo = MagicMock()
    svc._policy._repo.get_platform = AsyncMock(return_value=None)
    return svc


async def _register(svc: Any, game_config: dict[str, Any] | None, **over: Any) -> None:
    with patch(_AUDIT, new=AsyncMock()):
        await svc.register(
            project_id=uuid.uuid4(),
            key="chinese-rummy",
            name="Chinese Rummy",
            payload_schema=_SCHEMA,
            validator_kind=ValidatorKind.WEBHOOK,
            validator_config={"url": "https://example.test/score"},
            retention_days=None,
            game_config=game_config,
            actor_user_id=uuid.uuid4(),
            actor_ip=None,
            **over,
        )


async def _update(svc: Any, existing: ActivityType, **over: Any) -> ActivityType:
    body: dict[str, Any] = {
        "name": existing.name,
        "payload_schema": existing.payload_schema,
        "validator_kind": existing.validator_kind,
        "validator_config": existing.validator_config,
        "retention_days": existing.retention_days,
        "group_config": existing.group_config,
    }
    body.update(over)
    with patch(_AUDIT, new=AsyncMock()):
        return await svc.update(
            project_id=existing.project_id,
            type_id=existing.id,
            actor_user_id=uuid.uuid4(),
            actor_ip=None,
            **body,
        )


class TestRegistration:
    async def test_the_canonical_form_is_what_is_stored(self) -> None:
        svc = _wire(_make_type())
        await _register(svc, _CONFIG)
        assert svc._repo.create.await_args.kwargs["game_config"] == _STORED

    async def test_a_worksheet_type_stores_no_game_config(self) -> None:
        svc = _wire(_make_type())
        await _register(svc, None)
        assert svc._repo.create.await_args.kwargs["game_config"] is None

    async def test_an_invalid_config_is_refused_before_anything_is_written(self) -> None:
        svc = _wire(_make_type())
        with pytest.raises(GameConfigInvalid):
            await _register(svc, {**_CONFIG, "min_set_size": 9})
        svc._repo.create.assert_not_awaited()

    async def test_a_game_cannot_also_be_a_group_type(self) -> None:
        svc = _wire(_make_type())
        with pytest.raises(GameConfigInvalid, match="group_config"):
            await _register(svc, _CONFIG, group_config={"consent": {"numerator": 1, "denominator": 2}})
        svc._repo.create.assert_not_awaited()


class TestEdit:
    async def test_changing_the_config_bumps_the_version(self) -> None:
        existing = _make_type(game_config=_STORED)
        svc = _wire(existing)
        await _update(svc, existing, game_config={**_CONFIG, "min_set_size": 4})
        kwargs = svc._repo.update.await_args.kwargs
        assert kwargs["bump_version"] is True
        assert kwargs["game_config"]["min_set_size"] == 4

    async def test_resubmitting_the_stored_config_is_not_a_change(self) -> None:
        existing = _make_type(game_config=_STORED)
        svc = _wire(existing)
        await _update(svc, existing, game_config=dict(_STORED))
        assert svc._repo.update.await_args.kwargs["bump_version"] is False

    async def test_an_equivalent_short_form_is_not_a_change_either(self) -> None:
        existing = _make_type(game_config=_STORED)
        svc = _wire(existing)
        await _update(svc, existing, game_config=dict(_CONFIG))
        assert svc._repo.update.await_args.kwargs["bump_version"] is False

    async def test_omitting_it_keeps_the_stored_value(self) -> None:
        existing = _make_type(game_config=_STORED)
        svc = _wire(existing)
        await _update(svc, existing, game_config=Keep.KEEP)
        kwargs = svc._repo.update.await_args.kwargs
        assert kwargs["game_config"] == _STORED
        assert kwargs["bump_version"] is False

    async def test_an_explicit_null_turns_the_game_off_and_bumps(self) -> None:
        existing = _make_type(game_config=_STORED)
        svc = _wire(existing)
        await _update(svc, existing, game_config=None)
        kwargs = svc._repo.update.await_args.kwargs
        assert kwargs["game_config"] is None
        assert kwargs["bump_version"] is True

    async def test_refused_while_a_round_is_live(self) -> None:
        existing = _make_type(game_config=_STORED)
        svc = _wire(existing, active=[_active(existing.id)])
        with pytest.raises(ActivityTypeActive):
            await _update(svc, existing, game_config={**_CONFIG, "turn_seconds": 120})
        svc._repo.update.assert_not_awaited()

    async def test_an_invalid_edit_is_refused(self) -> None:
        existing = _make_type(game_config=_STORED)
        svc = _wire(existing)
        with pytest.raises(GameConfigInvalid):
            await _update(svc, existing, game_config={**_CONFIG, "unit": "radical"})

    async def test_an_admin_edit_of_a_platform_type_carries_the_config_through(self) -> None:
        from contexts.activities.domain.models import ActivityTypeScope

        existing = _make_type(game_config=_STORED, scope=ActivityTypeScope.PLATFORM, project_id=None)
        svc = _wire(existing)
        with patch(_AUDIT, new=AsyncMock()):
            await svc.update_platform_type(
                type_id=existing.id,
                name="renamed",
                retention_days=None,
                expose_payload_to_agent=True,
                echo_includes_content=False,
                actor_user_id=uuid.uuid4(),
                actor_ip=None,
            )
        kwargs = svc._repo.update.await_args.kwargs
        assert kwargs["game_config"] == _STORED
        assert kwargs["bump_version"] is False
