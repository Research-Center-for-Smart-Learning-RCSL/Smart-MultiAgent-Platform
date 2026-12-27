"""Activities domain errors → RFC 7807 registration (Chapter §30).

Dispatch + 500 fallback live in ``shared_kernel.errors.context_handler``.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI

from contexts.activities.domain import errors
from contexts.activities.domain.game import errors as game_errors
from shared_kernel.errors.context_handler import ErrorMap, register_context_handler

_MAP: ErrorMap = {
    errors.ActivityTypeNotFound: (
        "activities/type-not-found",
        404,
        "Activity type not found",
    ),
    errors.SessionNotFound: (
        "activities/session-not-found",
        404,
        "Activity session not found",
    ),
    errors.ActivityActivationNotFound: (
        "activities/activation-not-found",
        404,
        "Activity activation not found",
    ),
    errors.ActivityAlreadyActive: (
        "activities/already-active",
        409,
        "A different activity is already active in this chatroom",
    ),
    errors.ActivityNotActive: (
        "activities/not-active",
        409,
        "This activity is not active in this chatroom",
    ),
    errors.SubmissionNotFound: (
        "activities/submission-not-found",
        404,
        "Activity submission not found",
    ),
    errors.ActivityTypeKeyConflict: (
        "activities/type-key-conflict",
        409,
        "An activity type with this key already exists in the project",
    ),
    errors.ActivityTypeActive: (
        "activities/type-active",
        409,
        "This activity type is active in a room; its schema or validator cannot be edited",
    ),
    errors.PayloadSchemaInvalid: (
        "activities/payload-schema-invalid",
        422,
        "The payload schema is not a well-formed JSON Schema",
    ),
    errors.ValidatorConfigInvalid: (
        "activities/validator-config-invalid",
        422,
        "The validator configuration is invalid",
    ),
    errors.CreativityScoringInvalid: (
        "activities/creativity-scoring-invalid",
        422,
        "The creativity scoring configuration is invalid",
    ),
    errors.RoundBriefInvalid: (
        "activities/round-brief-invalid",
        422,
        "The round brief is invalid",
    ),
    errors.SubmissionPayloadInvalid: (
        "activities/submission-payload-invalid",
        422,
        "The submission payload violates the activity type schema",
    ),
    # 409 rather than 422: the request is well-formed and was legal when the type
    # was authored — what conflicts is the platform policy's current state.
    errors.ActivityTypeViolatesPolicy: (
        "activities/type-violates-policy",
        409,
        "This activity type conflicts with the platform activity policy",
    ),
    errors.ActivityPolicyVersionMismatch: (
        "activities/policy-version-mismatch",
        409,
        "The activity policy changed since this form was loaded",
    ),
    errors.ActivityPolicyInconsistent: (
        "activities/policy-inconsistent",
        422,
        "The activity policy contradicts itself",
    ),
    errors.PlatformActivityTypeReadOnly: (
        "activities/platform-type-read-only",
        403,
        "This activity type is owned by the platform and cannot be changed from a project",
    ),
    errors.ActivityTypeNotOptedIn: (
        "activities/type-not-opted-in",
        404,
        "This project has not enabled that platform activity type",
    ),
    errors.ExampleCourseNotFound: (
        "activities/example-course-not-found",
        404,
        "No shipped course with that key",
    ),
    errors.GroupConfigInvalid: (
        "activities/group-config-invalid",
        422,
        "The group consent configuration is invalid",
    ),
    errors.ActivityTypeNotGroupSubmittable: (
        "activities/type-not-group-submittable",
        409,
        "This activity type is not submittable by a group",
    ),
    errors.GroupProposalNotFound: (
        "activities/group-proposal-not-found",
        404,
        "Group proposal not found",
    ),
    errors.GroupProposalAlreadyOpen: (
        "activities/group-proposal-already-open",
        409,
        "This group already has an open proposal for this activity",
    ),
    errors.GroupProposalResolved: (
        "activities/group-proposal-resolved",
        409,
        "This group proposal has already been decided",
    ),
    errors.NotAGroupMember: (
        "activities/not-a-group-member",
        403,
        "You do not belong to that member group",
    ),
    errors.MemberGroupNotBoundToRoom: (
        "activities/member-group-not-bound",
        403,
        "That member group is not available in this chatroom",
    ),
    errors.RoomCreatorNotInRoomGroup: (
        "activities/room-creator-not-in-room-group",
        403,
        "The room creator facilitates the room group and cannot propose or vote in it",
    ),
    errors.RoomGroupBallotUnavailable: (
        "activities/room-group-ballot-unavailable",
        503,
        "Could not tell who is in the room right now; try again in a moment",
    ),
    # Chinese Rummy ([R30.50] to [R30.55]). Each violation is mapped on its own: the
    # nearest-ancestor dispatch would otherwise give every subclass the base slug,
    # and the client chooses its message from the slug.
    game_errors.GameVersionConflict: (
        "activities/game-version-conflict",
        409,
        "The game moved on; reload it and try again",
    ),
    game_errors.GameNotYourTurn: ("activities/game-not-your-turn", 409, "It is not your turn"),
    game_errors.GameFinished: ("activities/game-finished", 409, "This game has finished"),
    game_errors.UnknownTile: ("activities/game-unknown-tile", 422, "That tile is not in this game"),
    game_errors.DuplicateTile: (
        "activities/game-duplicate-tile",
        422,
        "A tile was used more than once",
    ),
    game_errors.TableTileRemoved: (
        "activities/game-table-tile-removed",
        422,
        "Every tile on the table must stay on the table",
    ),
    game_errors.NoTilePlayed: (
        "activities/game-no-tile-played",
        422,
        "A play must add at least one tile from your rack",
    ),
    game_errors.TileNotInRack: (
        "activities/game-tile-not-in-rack",
        422,
        "A tile you placed is not in your rack",
    ),
    game_errors.SetTooSmall: ("activities/game-set-too-small", 422, "A set has too few tiles"),
    game_errors.SetTooLarge: ("activities/game-set-too-large", 422, "A set has too many tiles"),
    game_errors.InvalidSet: ("activities/game-invalid-set", 422, "A set is not a valid word"),
    # Answered exactly as an invalid set, so a player learns nothing about placement.
    game_errors.MisplacedSet: ("activities/game-invalid-set", 422, "A set is not a valid word"),
    game_errors.SetStructureInvalid: (
        "activities/game-set-structure-invalid",
        422,
        "A set's structure does not fit this game",
    ),
    game_errors.DismantleLimitExceeded: (
        "activities/game-dismantle-limit",
        422,
        "This would take apart more sets than the team is allowed",
    ),
    game_errors.GameConfigInvalid: (
        "activities/game-config-invalid",
        422,
        "The game configuration is invalid",
    ),
    game_errors.GameNotFound: ("activities/game-not-found", 404, "No game in this room"),
    game_errors.GameNotParticipant: (
        "activities/game-not-participant",
        403,
        "You do not have a seat in this game",
    ),
    game_errors.GameRosterInvalid: (
        "activities/game-roster-invalid",
        409,
        "The connected participants cannot form a game",
    ),
    game_errors.GameSubmissionRefused: (
        "activities/game-submission-refused",
        409,
        "Moves in this activity are made on the game board",
    ),
    game_errors.LexiconUnavailable: (
        "activities/lexicon-unavailable",
        503,
        "The word list for this game is not available",
    ),
    game_errors.LexiconUnplaced: (
        "activities/game-lexicon-unplaced",
        409,
        "The word list for this game does not record where components go",
    ),
    game_errors.LexiconInvalid: (
        "activities/lexicon-invalid",
        503,
        "The word list for this game is not available",
    ),
    game_errors.DeckGenerationError: (
        "activities/game-deck-generation",
        422,
        "A game could not be dealt from the word list",
    ),
    game_errors.DealSetInvalid: (
        "activities/deal-set-invalid",
        503,
        "The deals for this game are not available",
    ),
    game_errors.DealUnavailable: (
        "activities/deal-unavailable",
        503,
        "The deal for this game is not available",
    ),
    game_errors.DealMismatch: (
        "activities/deal-mismatch",
        409,
        "The deal for this game cannot be played here",
    ),
}


def _extras(exc: Exception) -> dict[str, Any]:
    """Structured problem members beyond title/detail.

    ``field`` is what lets the client render a translated refusal naming the
    offending switch; ``detail`` alone carries it only as untranslated English
    prose ([R30.30] requires the facilitator be told what is wrong).
    """
    extras: dict[str, Any] = {}
    if isinstance(exc, errors.ActivityTypeViolatesPolicy):
        extras["field"] = exc.field
    if isinstance(exc, game_errors.GameRuleError) and exc.set_index is not None:
        extras["set_index"] = exc.set_index
    if isinstance(exc, game_errors.DealMismatch) and exc.seats_required is not None:
        extras["seats_required"] = exc.seats_required
    return extras


def register(app: FastAPI) -> None:
    register_context_handler(app, errors.ActivitiesError, _MAP, _extras)


__all__ = ["register"]
