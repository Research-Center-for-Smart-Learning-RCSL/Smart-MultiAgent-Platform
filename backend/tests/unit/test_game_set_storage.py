"""How a set is written to JSONB and to the staging store (phase 3, AC-4).

A set of a game that judges placement is stored as ``{"tiles", "structure"}``;
every other set stays a plain list, so a game stored before phase 3 reads unchanged.
"""

from __future__ import annotations

import json

from contexts.activities.domain.game import Structure
from contexts.activities.infrastructure.game_staging_store import StoredStaging, _parse
from contexts.activities.infrastructure.repositories.game_repo import _placed_sets, _stored_sets

LR, TB = Structure.LEFT_RIGHT, Structure.TOP_BOTTOM


def test_a_set_without_structure_stays_a_list() -> None:
    assert _stored_sets([(3, 1), (2, 4, 5)]) == [[3, 1], [2, 4, 5]]
    assert _stored_sets([(3, 1)], (None,)) == [[3, 1]]


def test_a_placed_set_carries_its_tiles_in_order_and_its_structure() -> None:
    stored = _stored_sets([(3, 1), (2, 4, 5)], (TB, None))
    assert stored == [{"tiles": [3, 1], "structure": "tb"}, [2, 4, 5]]
    assert _placed_sets(json.loads(json.dumps(stored))) == (((3, 1), (2, 4, 5)), (TB, None))


def test_a_table_stored_before_phase_3_reads_as_sets_without_structure() -> None:
    assert _placed_sets([[1, 2], [3, 4]]) == (((1, 2), (3, 4)), (None, None))


def test_staging_keeps_its_structures_and_reads_old_entries_without_them() -> None:
    staging = StoredStaging(version=2, seat=1, sets=((1, 0), (4,)), loose=(7,), structures=(LR, None))
    raw = json.dumps(
        {
            "version": staging.version,
            "seat": staging.seat,
            "sets": [list(s) for s in staging.sets],
            "loose": list(staging.loose),
            "structures": ["lr", None],
        }
    )
    assert _parse(raw) == staging
    old = json.dumps({"version": 2, "seat": 1, "sets": [[1, 0]], "loose": []})
    parsed = _parse(old)
    assert parsed is not None
    assert parsed.structures == ()


def test_a_staging_entry_with_an_unknown_structure_is_not_shown() -> None:
    raw = json.dumps({"version": 1, "seat": 0, "sets": [[1, 0]], "loose": [], "structures": ["in"]})
    assert _parse(raw) is None
