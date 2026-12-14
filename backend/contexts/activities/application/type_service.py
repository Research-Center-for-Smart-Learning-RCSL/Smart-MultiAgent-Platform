"""Activity-type registration/list/soft-delete (Chapter §30, R30.02).

Validates the payload schema is well-formed JSON Schema and that a referenced
in-process ``validator_id`` is registered, both at registration time. Caller owns
commit; audit rows are emitted on the caller's transaction.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from contexts.activities.application.policy_service import ActivityPolicyService
from contexts.activities.application.validators.registry import (
    get_config_validator,
    get_schema_config_validator,
    is_registered,
)
from contexts.activities.application.validators.schema import validate_schema_wellformed
from contexts.activities.domain.creativity_judge import validate_creativity_scoring
from contexts.activities.domain.errors import (
    ActivityTypeActive,
    ActivityTypeNotFound,
    CreativityScoringInvalid,
    GroupConfigInvalid,
    PlatformActivityTypeReadOnly,
    ValidatorConfigInvalid,
)
from contexts.activities.domain.game import assert_game_type_shape, parse_game_config
from contexts.activities.domain.game.errors import GameConfigInvalid
from contexts.activities.domain.group_consent import validate_group_config
from contexts.activities.domain.models import ActivityType, ActivityTypeScope, Keep, ValidatorKind
from contexts.activities.infrastructure.repositories.activation_repo import ActivationRepository
from contexts.activities.infrastructure.repositories.optin_repo import (
    ProjectActivityTypeOptInRepository,
)
from contexts.activities.infrastructure.repositories.type_repo import ActivityTypeRepository
from shared_kernel import audit


@dataclass(frozen=True, slots=True)
class TypeRegistration:
    """A registered type plus the advisory warnings the act produced.

    ``shadowed_by_platform`` says the project now holds two live types under one
    ``key``: this one and a platform-scoped type it opted into ([R30.02]). The
    registration is **not** refused -- a project-scoped copy of a shipped example
    is a supported outcome ([R30.28]), and the CLI seeder's approved behaviour
    depends on it -- but every consumer that resolves a type by key alone
    (workflow reactive rules, the frontend plugin registry, an async validator
    envelope) will match both, so the acting owner has to be told.
    """

    activity_type: ActivityType
    shadowed_by_platform: bool


def _normalize_creativity_scoring(
    raw: dict[str, Any] | None, *, scope: ActivityTypeScope
) -> dict[str, Any] | None:
    """The scoring gate both write paths run. A platform type cannot carry it:
    the judge agent belongs to one project, and a platform type to none."""
    if raw is None:
        return None
    if scope is ActivityTypeScope.PLATFORM:
        raise CreativityScoringInvalid("a platform activity type cannot carry creativity scoring")
    return validate_creativity_scoring(raw)


def _normalize_game_config(
    raw: dict[str, Any] | None, *, group_config: dict[str, Any] | None
) -> dict[str, Any] | None:
    """The game gate both write paths run ([R30.50]).

    Returns the canonical stored form, so resubmitting a stored config is not an
    edit and the defaults are written down rather than re-derived at read time.
    """
    if raw is None:
        return None
    if group_config is not None:
        raise GameConfigInvalid("a game type cannot also declare group_config")
    return parse_game_config(raw).to_dict()


def _assert_group_config(raw: dict[str, Any] | None) -> None:
    """The consent-fraction gate both write paths run ([R30.40]).

    Lifts the domain's ``ValueError`` into the context's own error so the API
    answers 422 with a slug rather than a 500 -- the shape
    ``_validate_validator_config`` already uses for the validator half.
    """
    if raw is None:
        return
    try:
        validate_group_config(raw)
    except ValueError as exc:
        raise GroupConfigInvalid(str(exc)) from exc


class ActivityTypeService:
    def __init__(self, db: AsyncSession) -> None:
        self._db = db
        self._repo = ActivityTypeRepository(db)
        self._activation_repo = ActivationRepository(db)
        self._optin_repo = ProjectActivityTypeOptInRepository(db)
        self._policy = ActivityPolicyService(db)

    async def register(
        self,
        *,
        project_id: uuid.UUID | None,
        key: str,
        name: str,
        payload_schema: dict[str, Any],
        validator_kind: ValidatorKind,
        validator_config: dict[str, Any],
        retention_days: int | None,
        actor_user_id: uuid.UUID,
        actor_ip: str | None,
        expose_payload_to_agent: bool = True,
        echo_includes_content: bool = False,
        scope: ActivityTypeScope = ActivityTypeScope.PROJECT,
        group_config: dict[str, Any] | None = None,
        default_time_limit_minutes: int | None = None,
        request_id: uuid.UUID | None = None,
        creativity_scoring: dict[str, Any] | None = None,
        game_config: dict[str, Any] | None = None,
    ) -> TypeRegistration:
        if (project_id is None) is (scope is ActivityTypeScope.PROJECT):
            # Caught by ck_activity_types_project_scope anyway, but a 500 from a
            # CHECK is a worse diagnosis than naming the inconsistent argument.
            raise ValueError(f"scope {scope.value!r} does not agree with project_id={project_id!r}")
        validate_schema_wellformed(payload_schema)
        self._validate_validator_config(validator_kind, validator_config, payload_schema=payload_schema)
        _assert_group_config(group_config)
        creativity_scoring = _normalize_creativity_scoring(creativity_scoring, scope=scope)
        game_config = _normalize_game_config(game_config, group_config=group_config)
        assert_game_type_shape(
            game_config,
            payload_schema=payload_schema,
            validator_kind=validator_kind,
            validator_config=validator_config,
            creativity_scoring=creativity_scoring,
        )
        # [R30.30] first gate: reject a violating type at authoring time so the
        # activation-time gate seldom has to fire in front of a class.
        await self._policy.assert_allows(
            expose_payload_to_agent=expose_payload_to_agent,
            echo_includes_content=echo_includes_content,
            retention_days=retention_days,
        )
        # After the policy gate, not before it: an existing type's early-rejection
        # ordering is what the policy tests assert, and a warning must never delay
        # a refusal. Project scope only -- the platform-install path registers with
        # `project_id=None` and has no usable set to shadow.
        shadowed_by_platform = (
            await self._shadows_opted_in_platform_key(project_id, key)
            if scope is ActivityTypeScope.PROJECT and project_id is not None
            else False
        )
        type_id = await self._repo.create(
            project_id=project_id,
            key=key,
            name=name,
            payload_schema=payload_schema,
            validator_kind=validator_kind,
            validator_config=validator_config,
            retention_days=retention_days,
            expose_payload_to_agent=expose_payload_to_agent,
            echo_includes_content=echo_includes_content,
            scope=scope,
            group_config=group_config,
            default_time_limit_minutes=default_time_limit_minutes,
            created_by=actor_user_id,
            creativity_scoring=creativity_scoring,
            game_config=game_config,
        )
        await audit.emit(
            self._db,
            audit.AuditEvent(
                action="activity_type.created",
                actor_user_id=actor_user_id,
                actor_ip=actor_ip,
                resource_type="activity_type",
                resource_id=type_id,
                metadata={
                    "project_id": str(project_id) if project_id is not None else None,
                    "scope": scope.value,
                    "key": key,
                    "validator_kind": validator_kind.value,
                },
                request_id=request_id,
            ),
        )
        created = await self._repo.get(type_id)
        if created is None:  # pragma: no cover — just inserted in this transaction
            raise ActivityTypeNotFound(str(type_id))
        return TypeRegistration(activity_type=created, shadowed_by_platform=shadowed_by_platform)

    async def _shadows_opted_in_platform_key(self, project_id: uuid.UUID, key: str) -> bool:
        """Whether this project's usable set already holds ``key`` as a platform type.

        Composed from two existing narrow reads rather than a join: the key lookup
        is scoped to platform rows, and the opt-in is the authorization record that
        decides whether such a row is in *this* project's usable set at all. A
        platform type nobody opted into is not a collision.
        """
        for candidate in await self._repo.list_platform_by_keys([key]):
            if await self._optin_repo.exists(project_id=project_id, activity_type_id=candidate.id):
                return True
        return False

    async def update(
        self,
        *,
        project_id: uuid.UUID,
        type_id: uuid.UUID,
        name: str,
        payload_schema: dict[str, Any],
        validator_kind: ValidatorKind,
        validator_config: dict[str, Any],
        retention_days: int | None,
        actor_user_id: uuid.UUID,
        actor_ip: str | None,
        expose_payload_to_agent: bool = True,
        echo_includes_content: bool = False,
        group_config: dict[str, Any] | None = None,
        default_time_limit_minutes: int | Keep | None = Keep.KEEP,
        request_id: uuid.UUID | None = None,
        creativity_scoring: dict[str, Any] | Keep | None = Keep.KEEP,
        game_config: dict[str, Any] | Keep | None = Keep.KEEP,
    ) -> ActivityType:
        """Edit an existing type's fields (``key`` is never editable, R30.23).

        Safe metadata (``name``, ``retention_days``, ``expose_payload_to_agent``,
        ``echo_includes_content``) may change any time. A change to a behavioral
        field (``payload_schema``/``validator_kind``/``validator_config``/
        ``group_config``) re-runs
        registration's validators, bumps ``version``, and is rejected while any
        active activation references the type — otherwise an in-flight activation
        would desync. The ``project_id`` guard keeps this tenant-safe (mirrors
        ``delete_type``).

        A platform-scoped type is read-only here ([R30.23]): 403, not the 404 the
        cross-project guard returns, because the type legitimately appears in this
        owner's list once opted in — what they lack is the capability, and only a
        platform admin has it (:meth:`update_platform_type`). The scope check runs
        before the project comparison because a platform row's ``project_id`` is
        NULL and would otherwise fall through to a misleading "not found".
        """
        existing = await self._repo.get(type_id)
        if existing is None:
            raise ActivityTypeNotFound(str(type_id))
        if existing.scope is ActivityTypeScope.PLATFORM:
            raise PlatformActivityTypeReadOnly(str(type_id))
        if existing.project_id != project_id:
            raise ActivityTypeNotFound(str(type_id))

        # `group_config` joins the behavioural set rather than the safe-metadata
        # one ([R30.40]): it governs a vote, and a threshold that moved under an
        # open proposal would change what a group already agreed to clear.
        # Normalized first, so resubmitting the stored rubric is not a change.
        scoring = (
            existing.creativity_scoring
            if isinstance(creativity_scoring, Keep)
            else _normalize_creativity_scoring(creativity_scoring, scope=existing.scope)
        )
        game = (
            existing.game_config
            if isinstance(game_config, Keep)
            else _normalize_game_config(game_config, group_config=group_config)
        )
        behavioral_changed = (
            payload_schema != existing.payload_schema
            or validator_kind != existing.validator_kind
            or validator_config != existing.validator_config
            or group_config != existing.group_config
            or scoring != existing.creativity_scoring
            or game != existing.game_config
        )
        if behavioral_changed:
            validate_schema_wellformed(payload_schema)
            self._validate_validator_config(validator_kind, validator_config, payload_schema=payload_schema)
            _assert_group_config(group_config)
            assert_game_type_shape(
                game,
                payload_schema=payload_schema,
                validator_kind=validator_kind,
                validator_config=validator_config,
                creativity_scoring=scoring,
            )
            if await self._activation_repo.list_active_for_type(type_id):
                raise ActivityTypeActive(str(type_id))

        # Outside the `behavioral_changed` branch on purpose: the three governance
        # fields are "safe metadata" under [R30.23] and may be edited at any time,
        # so an owner could flip expose_payload_to_agent without touching the
        # schema or validator. Checking only behavioral edits would leave the
        # policy trivially bypassable ([R30.30]).
        await self._policy.assert_allows(
            expose_payload_to_agent=expose_payload_to_agent,
            echo_includes_content=echo_includes_content,
            retention_days=retention_days,
        )

        await self._repo.update(
            type_id,
            name=name,
            payload_schema=payload_schema,
            validator_kind=validator_kind,
            validator_config=validator_config,
            retention_days=retention_days,
            expose_payload_to_agent=expose_payload_to_agent,
            echo_includes_content=echo_includes_content,
            bump_version=behavioral_changed,
            group_config=group_config,
            # [R30.46]: when the next round ends, not how it is scored, so it is
            # safe metadata: no version bump, editable while a round runs.
            default_time_limit_minutes=default_time_limit_minutes,
            actor_user_id=actor_user_id,
            creativity_scoring=scoring,
            game_config=game,
        )
        updated = await self._repo.get(type_id)
        if updated is None:  # pragma: no cover — just updated in this transaction
            raise ActivityTypeNotFound(str(type_id))
        await audit.emit(
            self._db,
            audit.AuditEvent(
                action="activity_type.updated",
                actor_user_id=actor_user_id,
                actor_ip=actor_ip,
                resource_type="activity_type",
                resource_id=type_id,
                metadata={
                    "project_id": str(project_id),
                    "version_bumped": behavioral_changed,
                    "version": updated.version,
                },
                request_id=request_id,
            ),
        )
        return updated

    async def update_platform_type(
        self,
        *,
        type_id: uuid.UUID,
        name: str,
        retention_days: int | None,
        expose_payload_to_agent: bool,
        echo_includes_content: bool,
        actor_user_id: uuid.UUID,
        actor_ip: str | None,
        request_id: uuid.UUID | None = None,
    ) -> ActivityType:
        """The platform admin's edit of an installed example ([R30.23], Q-4).

        Four fields, and no more: the ones a governance-policy conflict can
        involve. ``key``, ``payload_schema`` and ``validator_config`` are not
        parameters at all rather than being validated away — the moment
        ``payload_schema`` is editable from the admin UI this stops being an
        install surface and becomes a course-authoring CMS, which §10 of the
        dossier rules out explicitly.

        This exists because the alternative is a dead end: both shipped examples
        set ``expose_payload_to_agent: true``, so an admin who locks that flag to
        false blocks them at activation with nobody able to fix it. The fix is that
        the owner of the row can edit the row.

        The policy is re-asserted rather than bypassed — an admin edits an example
        *into* compliance, they do not exempt it ([R30.30]).
        """
        existing = await self._repo.get(type_id)
        if existing is None:
            raise ActivityTypeNotFound(str(type_id))
        if existing.scope is not ActivityTypeScope.PLATFORM:
            # A project's type is the project owner's to edit; the admin surface
            # is read-only over those ([R30.31]).
            raise ActivityTypeNotFound(str(type_id))

        await self._policy.assert_allows(
            expose_payload_to_agent=expose_payload_to_agent,
            echo_includes_content=echo_includes_content,
            retention_days=retention_days,
        )

        await self._repo.update(
            type_id,
            name=name,
            payload_schema=existing.payload_schema,
            validator_kind=existing.validator_kind,
            validator_config=existing.validator_config,
            retention_days=retention_days,
            expose_payload_to_agent=expose_payload_to_agent,
            echo_includes_content=echo_includes_content,
            # Carried through unchanged, exactly like `payload_schema` above:
            # `group_config` is a behavioural definition field, and the admin
            # install surface deliberately does not author those (§6 of the
            # dossier). Omitting it would null the fraction on every admin edit.
            group_config=existing.group_config,
            creativity_scoring=existing.creativity_scoring,
            game_config=existing.game_config,
            # No behavioral field can change here, so `version` never moves — and
            # the "rejected while an activation is live" rule that guards a
            # behavioral edit does not apply either. A governance flag must stay
            # editable while a class is running; that is the whole point.
            bump_version=False,
        )
        await audit.emit(
            self._db,
            audit.AuditEvent(
                action="activity_type.updated",
                actor_user_id=actor_user_id,
                actor_ip=actor_ip,
                resource_type="activity_type",
                resource_id=type_id,
                metadata={
                    "scope": ActivityTypeScope.PLATFORM.value,
                    "version_bumped": False,
                    "previous": {
                        "name": existing.name,
                        "retention_days": str(existing.retention_days),
                        "expose_payload_to_agent": str(existing.expose_payload_to_agent),
                        "echo_includes_content": str(existing.echo_includes_content),
                    },
                },
                request_id=request_id,
            ),
        )
        updated = await self._repo.get(type_id)
        if updated is None:  # pragma: no cover — just updated in this transaction
            raise ActivityTypeNotFound(str(type_id))
        return updated

    async def list_types(self, project_id: uuid.UUID) -> Sequence[ActivityType]:
        return await self._repo.list_for_project(project_id)

    async def list_owned_types(self, project_id: uuid.UUID) -> Sequence[ActivityType]:
        """Types this project owns, as opposed to :meth:`list_types`' usable set."""
        return await self._repo.list_owned_by_project(project_id)

    async def list_platform_types(self) -> Sequence[ActivityType]:
        return await self._repo.list_platform()

    async def get_type(self, type_id: uuid.UUID) -> ActivityType | None:
        return await self._repo.get(type_id)

    async def soft_delete(
        self,
        *,
        type_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        actor_ip: str | None,
        request_id: uuid.UUID | None = None,
        extra_metadata: dict[str, str] | None = None,
    ) -> None:
        """Tombstone a type and record it.

        ``extra_metadata`` merges into the audit event so a caller can record what
        its own cascade did — the admin path uses it for the count of opt-ins it
        revoked. A caller's key wins on collision, which is why callers pass keys
        of their own rather than overriding ``scope`` or ``key``.
        """
        existing = await self._repo.get(type_id)
        if existing is None:
            raise ActivityTypeNotFound(str(type_id))
        await self._repo.soft_delete(type_id)
        metadata: dict[str, Any] = {
            "project_id": str(existing.project_id) if existing.project_id is not None else None,
            "scope": existing.scope.value,
            "key": existing.key,
        }
        metadata.update(extra_metadata or {})
        await audit.emit(
            self._db,
            audit.AuditEvent(
                action="activity_type.deleted",
                actor_user_id=actor_user_id,
                actor_ip=actor_ip,
                resource_type="activity_type",
                resource_id=type_id,
                metadata=metadata,
                request_id=request_id,
            ),
        )

    @staticmethod
    def _validate_validator_config(
        kind: ValidatorKind, config: dict[str, Any], *, payload_schema: dict[str, Any]
    ) -> None:
        """The single validator gate both write paths run.

        ``payload_schema`` is unused by the ``WEBHOOK`` and ``MCP`` branches. It is
        a parameter rather than a second method so a future write path cannot wire
        up one check and forget the other -- the cost is paid once here, the
        correctness risk would be paid on every change.
        """
        if kind is ValidatorKind.IN_PROCESS:
            vid = str(config.get("validator_id", ""))
            if not vid or not is_registered(vid):
                raise ValidatorConfigInvalid(f"unknown in-process validator_id {vid!r}")
            # A registered validator may declare required config (e.g. exact_match's
            # field/expected); reject a malformed config here rather than deferring
            # it to a per-submission error verdict.
            config_validator = get_config_validator(vid)
            if config_validator is not None:
                config_validator(config)
            # The cross-field rules a config check cannot state because it never
            # sees the schema (filled_count's min_filled vs the declared property
            # count). Mirrors the course loader, which has always run this hook.
            # Note it is not the only gate on those values: it returns early rather
            # than raising for a config the check above already owns.
            schema_config_validator = get_schema_config_validator(vid)
            if schema_config_validator is not None:
                schema_config_validator(config, payload_schema)
        elif kind is ValidatorKind.WEBHOOK:
            if not str(config.get("url", "")):
                raise ValidatorConfigInvalid("webhook validator requires a 'url'")
        elif kind is ValidatorKind.MCP:
            if not str(config.get("tool_name", "")):
                raise ValidatorConfigInvalid("mcp validator requires a 'tool_name'")
            # agent_id/binding_id are UUID references dispatched by the worker; a
            # non-UUID value here would crash the async worker (uuid.UUID(...)
            # ValueError) into a redelivery loop instead of a clean error verdict,
            # so reject the malformed config at registration.
            for field in ("agent_id", "binding_id"):
                raw = config.get(field)
                if not raw:
                    raise ValidatorConfigInvalid(f"mcp validator requires '{field}'")
                try:
                    uuid.UUID(str(raw))
                except ValueError:
                    raise ValidatorConfigInvalid(f"mcp validator '{field}' must be a UUID") from None


__all__ = ["ActivityTypeService", "TypeRegistration"]
