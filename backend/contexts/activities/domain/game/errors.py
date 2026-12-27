"""Rule violations and configuration errors of a Chinese Rummy game ([R30.50], [R30.51]).

A rule violation is raised before any state change, so a rejected play leaves the
game untouched. ``set_index`` points at the offending set of a proposed table when
one set is to blame; the HTTP status of each code is assigned in
``interfaces/error_mapping.py`` like every other activities error.
"""

from __future__ import annotations

from contexts.activities.domain.errors import ActivitiesError


class GameRuleError(ActivitiesError):
    code = "activities/game-rule"

    def __init__(self, message: str = "", *, set_index: int | None = None) -> None:
        super().__init__(message or self.code)
        self.set_index = set_index

    @property
    def public_code(self) -> str:
        """The code the player is answered with, which may say less than ``code``."""
        return self.code


class GameVersionConflict(GameRuleError):
    """The caller acted on a view older than the server's state."""

    code = "activities/game-version-conflict"


class GameNotYourTurn(GameRuleError):
    code = "activities/game-not-your-turn"


class GameFinished(GameRuleError):
    code = "activities/game-finished"


class UnknownTile(GameRuleError):
    code = "activities/game-unknown-tile"


class DuplicateTile(GameRuleError):
    """One tile appears twice in a proposed table."""

    code = "activities/game-duplicate-tile"


class TableTileRemoved(GameRuleError):
    """A tile that was on the table is missing from the proposed table."""

    code = "activities/game-table-tile-removed"


class NoTilePlayed(GameRuleError):
    """A play must add at least one tile from the player's rack."""

    code = "activities/game-no-tile-played"


class TileNotInRack(GameRuleError):
    """A newly placed tile is not in the acting player's rack."""

    code = "activities/game-tile-not-in-rack"


class SetTooSmall(GameRuleError):
    code = "activities/game-set-too-small"


class SetTooLarge(GameRuleError):
    code = "activities/game-set-too-large"


class InvalidSet(GameRuleError):
    """The lexicon does not accept this set of tiles."""

    code = "activities/game-invalid-set"


class MisplacedSet(InvalidSet):
    """The tiles form a character, but only in another order or structure ([R30.55]).

    Recorded under its own code for the research team and answered as an invalid set,
    so the board never hints that only the placement is wrong.
    """

    code = "activities/game-set-misplaced"

    @property
    def public_code(self) -> str:
        return InvalidSet.code


class SetStructureInvalid(GameRuleError):
    """A proposal names a structure where the game takes none, or omits one it needs.

    The board always sends one per two-tile set when the game judges placement, so
    this is a malformed request and costs nothing.
    """

    code = "activities/game-set-structure-invalid"


class DismantleLimitExceeded(GameRuleError):
    code = "activities/game-dismantle-limit"


class GameConfigInvalid(ActivitiesError):
    """``game_config`` or the rules derived from it are out of range (422)."""

    code = "activities/game-config-invalid"


class GameNotFound(ActivitiesError):
    """The room has no game for the caller to read or act on (404)."""

    code = "activities/game-not-found"


class GameNotParticipant(ActivitiesError):
    """The caller can see the room's game but holds no seat in it (403)."""

    code = "activities/game-not-participant"


class GameRosterInvalid(ActivitiesError):
    """The participants connected at start cannot form a game (409)."""

    code = "activities/game-roster-invalid"


class GameSubmissionRefused(ActivitiesError):
    """A game type takes no submissions: its turns are recorded by the game itself (409)."""

    code = "activities/game-submission-refused"


class LexiconUnavailable(ActivitiesError):
    """The word list a game type names cannot be loaded on this server (503)."""

    code = "activities/lexicon-unavailable"


class LexiconUnplaced(ActivitiesError):
    """The type judges placement and its lexicon does not record structures (409)."""

    code = "activities/game-lexicon-unplaced"


class LexiconInvalid(ActivitiesError):
    """A lexicon pack is malformed, or an entry breaks the pack's own invariants."""

    code = "activities/lexicon-invalid"


class DeckGenerationError(ActivitiesError):
    """No deal satisfying the constraints could be built from the lexicon."""

    code = "activities/game-deck-generation"


class DealSetInvalid(ActivitiesError):
    """A deal set file is malformed (503 at start: the server's data is at fault)."""

    code = "activities/deal-set-invalid"


class DealUnavailable(ActivitiesError):
    """The deal a game type names cannot be found on this server (503)."""

    code = "activities/deal-unavailable"


class DealMismatch(ActivitiesError):
    """The named deal cannot be played here: other pack, other rules or other seat count (409)."""

    code = "activities/deal-mismatch"

    def __init__(self, message: str = "", *, seats_required: int | None = None) -> None:
        super().__init__(message or self.code)
        self.seats_required = seats_required
