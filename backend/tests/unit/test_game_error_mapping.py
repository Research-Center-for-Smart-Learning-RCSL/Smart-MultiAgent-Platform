"""Every game error resolves to its own status and slug ([R30.50] to [R30.55]).

The handler dispatches on the nearest mapped ancestor, so an unmapped subclass of
``GameRuleError`` would silently take its parent's slug and the client, which picks
its message from the slug, could not tell a stale version from an invalid word.
"""

from __future__ import annotations

import inspect

import pytest

from contexts.activities.domain.game import errors as game_errors
from contexts.activities.interfaces.error_mapping import _MAP, _extras
from shared_kernel.errors.context_handler import resolve_spec

_ERRORS = [
    cls
    for _, cls in inspect.getmembers(game_errors, inspect.isclass)
    if issubclass(cls, Exception) and cls.__module__ == game_errors.__name__
]


def test_the_scan_finds_the_game_errors() -> None:
    assert len(_ERRORS) >= 19


@pytest.mark.parametrize("error", _ERRORS, ids=lambda e: e.__name__)
def test_every_game_error_is_mapped_by_its_own_class(error: type[Exception]) -> None:
    if error is game_errors.GameRuleError:
        pytest.skip("the abstract parent of the rule violations")
    assert error in _MAP, f"{error.__name__} would fall back to a parent's slug"
    slug, status, _ = _MAP[error]
    assert slug.startswith("activities/")
    assert 400 <= status < 600


def test_slugs_are_unique_across_the_whole_map() -> None:
    slugs = [spec[0] for spec in _MAP.values()]
    duplicated = {s for s in slugs if slugs.count(s) > 1}
    # The two lexicon failures share one slug on purpose: the facilitator is told
    # only that the word list is unavailable. A misplaced set is answered as an
    # invalid one, so the board gives no hint about placement (phase 3 Q-7).
    assert duplicated <= {"activities/lexicon-unavailable", "activities/game-invalid-set"}
    assert _MAP[game_errors.MisplacedSet] == _MAP[game_errors.InvalidSet]


def test_a_misplaced_set_is_recorded_apart_and_answered_as_an_invalid_one() -> None:
    exc = game_errors.MisplacedSet(set_index=1)
    assert exc.code == "activities/game-set-misplaced"
    assert exc.public_code == game_errors.InvalidSet.code
    assert game_errors.InvalidSet().public_code == game_errors.InvalidSet.code


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (game_errors.GameVersionConflict, 409),
        (game_errors.GameNotYourTurn, 409),
        (game_errors.GameFinished, 409),
        (game_errors.InvalidSet, 422),
        (game_errors.GameNotFound, 404),
        (game_errors.GameNotParticipant, 403),
        (game_errors.LexiconUnavailable, 503),
    ],
)
def test_the_statuses_clients_branch_on(error: type[Exception], status: int) -> None:
    assert resolve_spec(error("x"), _MAP)[1] == status


def test_a_rejected_set_says_which_set() -> None:
    exc = game_errors.InvalidSet("not a word", set_index=2)
    assert _extras(exc) == {"set_index": 2}
    assert _extras(game_errors.GameVersionConflict()) == {}


@pytest.mark.parametrize(
    "error",
    [e for e in _ERRORS if issubclass(e, game_errors.GameRuleError) and e is not game_errors.GameRuleError],
    ids=lambda e: e.__name__,
)
def test_a_rule_error_carries_the_slug_the_client_receives(error: type[game_errors.GameRuleError]) -> None:
    assert _MAP[error][0] == error().public_code
