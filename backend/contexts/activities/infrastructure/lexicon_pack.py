"""Reads a lexicon pack from the deployment's data directory ([R30.55]).

A pack is one JSON file named ``<key>.json``. The key is validated before it touches
the filesystem, so a type's ``game_config`` can never name a path outside the
directory, and size limits bound what a mistaken or hostile pack can cost at load.
See ``docs/tasks/2026-12-14-chinese-rummy-activity/spec.md`` (D-4) for the design.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from contexts.activities.domain.game.config import LEXICON_KEY
from contexts.activities.domain.game.errors import LexiconInvalid
from contexts.activities.domain.game.lexicon import LexiconEntry, PackLexicon
from contexts.activities.domain.game.model import MAX_SET_SIZE, Structure, TileUnit

MAX_PACK_BYTES = 32 * 1024 * 1024
MAX_ENTRIES = 500_000

_Tile = Annotated[str, StringConstraints(min_length=1, max_length=4)]


class _Entry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    text: Annotated[str, StringConstraints(min_length=1, max_length=16)]
    parts: list[_Tile] | None = Field(default=None, max_length=MAX_SET_SIZE)
    structure: Structure | None = None


class _Pack(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    # Format 2 adds a component entry's structure; a format 1 pack still loads.
    format: Literal[1, 2]
    version: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    equivalents: list[list[_Tile]] = Field(default_factory=list, max_length=10_000)
    component: list[_Entry] = Field(default_factory=list, max_length=MAX_ENTRIES)
    character: list[_Entry] = Field(default_factory=list, max_length=MAX_ENTRIES)


def load_lexicon_pack(directory: Path, key: str) -> PackLexicon:
    if not LEXICON_KEY.fullmatch(key):
        raise LexiconInvalid("a lexicon key is 1 to 64 letters, digits, hyphens or underscores")
    path = directory / f"{key}.json"
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise LexiconInvalid(f"lexicon pack {key!r} is not available") from exc
    if size > MAX_PACK_BYTES:
        raise LexiconInvalid(f"lexicon pack {key!r} is larger than {MAX_PACK_BYTES} bytes")
    try:
        raw = json.loads(path.read_bytes())
    # RecursionError is what json raises for a pathologically nested file, which is
    # damage to a pack like any other and must not surface as a 500.
    except (OSError, ValueError, RecursionError) as exc:
        raise LexiconInvalid(f"lexicon pack {key!r} is not readable JSON") from exc
    return parse_lexicon_pack(raw)


def parse_lexicon_pack(raw: object) -> PackLexicon:
    try:
        pack = _Pack.model_validate(raw)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        raise LexiconInvalid(f"malformed lexicon pack at {where}: {first['msg']}") from exc
    if pack.format < 2 and any(e.structure is not None for e in pack.component):
        raise LexiconInvalid("a format 1 lexicon pack cannot record structures")
    if any(e.structure is not None for e in pack.character):
        raise LexiconInvalid("only a component entry can record a structure")
    component = [_component_entry(e) for e in pack.component]
    character = [LexiconEntry(text=e.text, parts=tuple(e.parts or e.text)) for e in pack.character]
    return PackLexicon(
        version=pack.version,
        entries={TileUnit.COMPONENT: component, TileUnit.CHARACTER: character},
        equivalents=pack.equivalents,
    )


def _component_entry(entry: _Entry) -> LexiconEntry:
    if not entry.parts:
        raise LexiconInvalid(f"component entry {entry.text!r} must list its parts")
    return LexiconEntry(text=entry.text, parts=tuple(entry.parts), structure=entry.structure)
