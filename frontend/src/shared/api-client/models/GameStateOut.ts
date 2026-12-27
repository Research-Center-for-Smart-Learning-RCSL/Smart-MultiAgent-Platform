/* generated using openapi-typescript-codegen -- do not edit */
/* istanbul ignore file */
/* tslint:disable */
/* eslint-disable */
import type { GameRulesOut } from './GameRulesOut';
import type { GameSummaryOut } from './GameSummaryOut';
import type { MoveOut } from './MoveOut';
import type { SeatOut } from './SeatOut';
import type { StagingOut } from './StagingOut';
import type { TileOut } from './TileOut';
/**
 * The game as one caller may see it.
 *
 * ``my_rack`` is the caller's own tiles and is null for a caller with no seat.
 * Every seat's tiles are in ``seats`` as well, since hands are open to the room;
 * the pile is a count.
 */
export type GameStateOut = {
    activation_id: string;
    dismantles_used: number;
    end_reason: ('all_racks_empty' | 'stalled' | 'time_up' | 'ended' | null);
    game_id: string;
    my_rack: (Array<TileOut> | null);
    my_seat: (number | null);
    pile_count: number;
    recent_moves: Array<MoveOut>;
    rules: GameRulesOut;
    seat: number;
    seats: Array<SeatOut>;
    staging: (StagingOut | null);
    status: 'active' | 'finished';
    summary: (GameSummaryOut | null);
    table: Array<Array<TileOut>>;
    table_forms: Array<Array<string>>;
    table_structures?: Array<('lr' | 'tb' | null)>;
    turn: number;
    turn_deadline: string;
    version: number;
};

