"""Chinese Rummy: the rules, the deal and the lexicon port ([R30.50] to [R30.55])."""

from contexts.activities.domain.game.config import GameConfig, parse_game_config, public_rules
from contexts.activities.domain.game.deck import Deal, generate_deal, partition_exists, playable_entries
from contexts.activities.domain.game.engine import (
    PENALISED_RULE_ERRORS,
    canonical_set,
    draw,
    expire_turns,
    finish,
    penalty_draw,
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
from contexts.activities.domain.game.turn_payload import (
    GAME_TURN_PAYLOAD_SCHEMA,
    GAME_TURN_VALIDATOR_ID,
    assert_game_type_shape,
    build_turn_payload,
    turn_detail,
    turn_payload_errors,
)

__all__ = [
    "GAME_TURN_PAYLOAD_SCHEMA",
    "GAME_TURN_VALIDATOR_ID",
    "MAX_SEATS",
    "MAX_SET_SIZE",
    "MIN_SEATS",
    "PENALISED_RULE_ERRORS",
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
    "assert_game_type_shape",
    "build_turn_payload",
    "canonical_set",
    "draw",
    "expire_turns",
    "finish",
    "generate_deal",
    "parse_game_config",
    "partition_exists",
    "penalty_draw",
    "play",
    "playable_entries",
    "public_rules",
    "start_game",
    "turn_detail",
    "turn_payload_errors",
]
