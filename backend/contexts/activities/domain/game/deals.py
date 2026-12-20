"""Fixed deals: the racks and pile every group of a game type plays ([R30.57]).

A study compares groups, so the material they play must be the same for all of
them; a deal drawn at random per game made difficulty a matter of luck. A deal set
is deployment data beside the lexicon packs and records what it was verified
against, the pack version and the rules, so a deal is never played under a pack or
rules it was not checked with.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from contexts.activities.domain.game.config import LEXICON_KEY, MAX_DISMANTLES_CEILING, GameConfig
from contexts.activities.domain.game.deck import Deal
from contexts.activities.domain.game.errors import DealMismatch, DealSetInvalid, DealUnavailable
from contexts.activities.domain.game.model import MAX_SEATS, MIN_SEATS, MIN_SET_SIZE_RANGE, TileUnit

DEAL_SET_FORMAT = 1
MAX_DEALS = 1000
MAX_DEAL_TILES = 200
MAX_TILE_CHARS = 8

_RULE_KEYS = ("unit", "min_set_size", "max_dismantles_per_turn")
# What `deals generate` keeps; a deal without this record was never put through the solver.
_VERIFIED = {"with_rearranging": "winnable", "without_rearranging": "not_winnable"}


@dataclass(frozen=True, slots=True)
class DealRules:
    """The rules a deal was verified under; a type must play it under the same."""

    unit: TileUnit
    min_set_size: int
    max_dismantles_per_turn: int | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "unit": self.unit.value,
            "min_set_size": self.min_set_size,
            "max_dismantles_per_turn": self.max_dismantles_per_turn,
        }


@dataclass(frozen=True, slots=True)
class DealSpec:
    id: str
    racks: tuple[tuple[str, ...], ...]
    pile: tuple[str, ...]
    verification: dict[str, Any]

    @property
    def seats(self) -> int:
        return len(self.racks)

    def to_deal(self) -> Deal:
        """Tile ids follow the racks in seat order, then the pile from its top."""
        tiles = [value for rack in self.racks for value in rack] + list(self.pile)
        hands: list[tuple[int, ...]] = []
        start = 0
        for rack in self.racks:
            hands.append(tuple(range(start, start + len(rack))))
            start += len(rack)
        return Deal(tiles=tuple(tiles), hands=tuple(hands), pile=tuple(range(start, len(tiles))))


@dataclass(frozen=True, slots=True)
class DealSet:
    version: str
    lexicon: str
    lexicon_version: str
    rules: DealRules
    deals: tuple[DealSpec, ...]

    def get(self, deal_id: str) -> DealSpec | None:
        return next((d for d in self.deals if d.id == deal_id), None)


def deal_rules_of(config: GameConfig) -> DealRules:
    return DealRules(
        unit=config.unit,
        min_set_size=config.min_set_size,
        max_dismantles_per_turn=config.max_dismantles_per_turn,
    )


def select_deal(
    deal_set: DealSet,
    *,
    config: GameConfig,
    lexicon_version: str,
    seats: int,
) -> DealSpec:
    """The deal a start of ``config`` plays, or why it cannot be played here."""
    if config.deal is None:
        raise DealUnavailable("this game type names no deal")
    spec = deal_set.get(config.deal)
    if spec is None:
        raise DealUnavailable(f"deal {config.deal!r} is not in deal set {config.deal_set!r}")
    if deal_set.lexicon != config.lexicon or deal_set.lexicon_version != lexicon_version:
        raise DealMismatch(
            f"deal set {config.deal_set!r} was verified against lexicon "
            f"{deal_set.lexicon} {deal_set.lexicon_version}, not {config.lexicon} {lexicon_version}"
        )
    if config.max_dismantles is not None:
        raise DealMismatch("a deal is verified without a limit over the whole round, and this type sets one")
    if deal_set.rules != deal_rules_of(config):
        raise DealMismatch(f"deal set {config.deal_set!r} was verified under other rules than this type's")
    if spec.seats != seats:
        raise DealMismatch(
            f"deal {spec.id!r} is for {spec.seats} players and {seats} are connected",
            seats_required=spec.seats,
        )
    return spec


def parse_deal_set(data: Any) -> DealSet:
    if not isinstance(data, Mapping):
        raise DealSetInvalid("a deal set must be an object")
    fmt = data.get("format")
    if type(fmt) is not int or fmt != DEAL_SET_FORMAT:
        raise DealSetInvalid(f"a deal set must have format {DEAL_SET_FORMAT}")
    version = _text(data, "version")
    lexicon = _text(data, "lexicon")
    if not LEXICON_KEY.fullmatch(lexicon):
        raise DealSetInvalid("lexicon must be a pack key")
    lexicon_version = _text(data, "lexicon_version")
    rules = _rules(data.get("rules"))
    raw_deals = data.get("deals")
    if not isinstance(raw_deals, list) or not raw_deals or len(raw_deals) > MAX_DEALS:
        raise DealSetInvalid(f"deals must be a list of 1 to {MAX_DEALS} deals")
    deals = tuple(_deal(raw, index) for index, raw in enumerate(raw_deals))
    ids = [d.id for d in deals]
    if len(set(ids)) != len(ids):
        raise DealSetInvalid("deal ids must be unique")
    return DealSet(
        version=version, lexicon=lexicon, lexicon_version=lexicon_version, rules=rules, deals=deals
    )


def deal_set_to_dict(deal_set: DealSet) -> dict[str, Any]:
    return {
        "format": DEAL_SET_FORMAT,
        "version": deal_set.version,
        "lexicon": deal_set.lexicon,
        "lexicon_version": deal_set.lexicon_version,
        "rules": deal_set.rules.to_dict(),
        "deals": [
            {
                "id": d.id,
                "racks": [list(rack) for rack in d.racks],
                "pile": list(d.pile),
                "verification": d.verification,
            }
            for d in deal_set.deals
        ],
    }


def _text(data: Mapping[str, Any], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip() or len(value) > 128:
        raise DealSetInvalid(f"{key} must be a non-empty string of at most 128 characters")
    return value


def _rules(raw: Any) -> DealRules:
    if not isinstance(raw, Mapping) or set(raw) != set(_RULE_KEYS):
        raise DealSetInvalid(f"rules must have exactly {', '.join(_RULE_KEYS)}")
    try:
        unit = TileUnit(raw["unit"])
    except ValueError as exc:
        raise DealSetInvalid("rules.unit must be 'component' or 'character'") from exc
    size = raw["min_set_size"]
    per_turn = raw["max_dismantles_per_turn"]
    low, high = MIN_SET_SIZE_RANGE
    if type(size) is not int or not low <= size <= high:
        raise DealSetInvalid(f"rules.min_set_size must be an integer from {low} to {high}")
    if per_turn is not None and (type(per_turn) is not int or not 1 <= per_turn <= MAX_DISMANTLES_CEILING):
        raise DealSetInvalid(
            f"rules.max_dismantles_per_turn must be an integer from 1 to {MAX_DISMANTLES_CEILING} or null"
        )
    return DealRules(unit=unit, min_set_size=size, max_dismantles_per_turn=per_turn)


def _deal(raw: Any, index: int) -> DealSpec:
    where = f"deals[{index}]"
    if not isinstance(raw, Mapping):
        raise DealSetInvalid(f"{where} must be an object")
    deal_id = raw.get("id")
    if not isinstance(deal_id, str) or not LEXICON_KEY.fullmatch(deal_id):
        raise DealSetInvalid(f"{where}.id must be 1 to 64 letters, digits, hyphens or underscores")
    racks_raw = raw.get("racks")
    if not isinstance(racks_raw, list) or not MIN_SEATS <= len(racks_raw) <= MAX_SEATS:
        raise DealSetInvalid(f"{where}.racks must hold {MIN_SEATS} to {MAX_SEATS} racks")
    racks = tuple(_values(rack, f"{where}.racks", allow_empty=False) for rack in racks_raw)
    pile = _values(raw.get("pile"), f"{where}.pile", allow_empty=True)
    if sum(len(r) for r in racks) + len(pile) > MAX_DEAL_TILES:
        raise DealSetInvalid(f"{where} has more than {MAX_DEAL_TILES} tiles")
    verification = raw.get("verification")
    if not isinstance(verification, Mapping) or any(
        verification.get(key) != value for key, value in _VERIFIED.items()
    ):
        raise DealSetInvalid(f"{where}.verification must record a deal winnable only by taking sets apart")
    return DealSpec(id=deal_id, racks=racks, pile=pile, verification=dict(verification))


def _values(raw: Any, where: str, *, allow_empty: bool) -> tuple[str, ...]:
    if not isinstance(raw, list) or (not raw and not allow_empty):
        raise DealSetInvalid(f"{where} must be a {'' if allow_empty else 'non-empty '}list of tiles")
    values: list[str] = []
    for value in raw:
        if not isinstance(value, str) or not value.strip() or len(value) > MAX_TILE_CHARS:
            raise DealSetInvalid(f"{where} holds a tile that is not 1 to {MAX_TILE_CHARS} characters")
        values.append(value)
    return tuple(values)


__all__ = [
    "DEAL_SET_FORMAT",
    "DealRules",
    "DealSet",
    "DealSpec",
    "deal_rules_of",
    "deal_set_to_dict",
    "parse_deal_set",
    "select_deal",
]
