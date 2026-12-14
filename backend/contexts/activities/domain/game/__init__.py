"""Chinese Rummy: the rules, the deal and the lexicon port ([R30.50] to [R30.55])."""

from contexts.activities.domain.game.config import GameConfig, parse_game_config
from contexts.activities.domain.game.deck import Deal, generate_deal, partition_exists, playable_entries
from contexts.activities.domain.game.engine import (
    canonical_set,
    draw,
    expire_turns,
    finish,
    play,
    start_game,
)
from contexts.activities.domain.game.lexicon import Lexicon, LexiconEntry, PackLexicon
from contexts.activities.domain.game.model import (
    MAX_SEATS,
    MAX_SET_SIZE,
    MIN_SEATS,
    EndReason,
    GameState,
    GameStatus,
    Move,
    MoveKind,
    Outcome,
    Rules,
    TileUnit,
)

__all__ = [
    "MAX_SEATS",
    "MAX_SET_SIZE",
    "MIN_SEATS",
    "Deal",
    "EndReason",
    "GameConfig",
    "GameState",
    "GameStatus",
    "Lexicon",
    "LexiconEntry",
    "Move",
    "MoveKind",
    "Outcome",
    "PackLexicon",
    "Rules",
    "TileUnit",
    "canonical_set",
    "draw",
    "expire_turns",
    "finish",
    "generate_deal",
    "parse_game_config",
    "partition_exists",
    "play",
    "playable_entries",
    "start_game",
]
