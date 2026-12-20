"""Reads a fixed deal set from the deployment's lexicon directory ([R30.57]).

A deal set is ``deals/<key>.json`` beside the packs it was dealt from. The key is
validated before it touches the filesystem, as a pack key is, and the file is
bounded in size before it is parsed; its content is validated by the domain parser.
"""

from __future__ import annotations

import json
from pathlib import Path

from contexts.activities.domain.game.config import LEXICON_KEY
from contexts.activities.domain.game.deals import DealSet, parse_deal_set
from contexts.activities.domain.game.errors import DealSetInvalid, DealUnavailable

MAX_DEAL_SET_BYTES = 4 * 1024 * 1024
DEALS_SUBDIRECTORY = "deals"


def deal_set_path(directory: Path, key: str) -> Path:
    if not LEXICON_KEY.fullmatch(key):
        raise DealSetInvalid("a deal set key is 1 to 64 letters, digits, hyphens or underscores")
    return directory / DEALS_SUBDIRECTORY / f"{key}.json"


def load_deal_set(directory: Path, key: str) -> DealSet:
    path = deal_set_path(directory, key)
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise DealUnavailable(f"deal set {key!r} is not available") from exc
    if size > MAX_DEAL_SET_BYTES:
        raise DealSetInvalid(f"deal set {key!r} is larger than {MAX_DEAL_SET_BYTES} bytes")
    try:
        raw = json.loads(path.read_bytes())
    except (OSError, ValueError, RecursionError) as exc:
        raise DealSetInvalid(f"deal set {key!r} is not readable JSON") from exc
    return parse_deal_set(raw)


__all__ = ["DEALS_SUBDIRECTORY", "MAX_DEAL_SET_BYTES", "deal_set_path", "load_deal_set"]
