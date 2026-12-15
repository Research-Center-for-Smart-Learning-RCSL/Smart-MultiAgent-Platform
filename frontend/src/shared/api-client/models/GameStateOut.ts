/* generated using openapi-typescript-codegen -- do not edit */
/* istanbul ignore file */
/* tslint:disable */
/* eslint-disable */
import type { GameRulesOut } from './GameRulesOut';
import type { SeatOut } from './SeatOut';
import type { TileOut } from './TileOut';
/**
 * The game as one caller may see it.
 *
 * ``my_rack`` is the caller's own tiles and is null for a caller with no seat.
 * Every other rack, and the pile, is a count.
 */
export type GameStateOut = {
    activation_id: string;
    dismantles_used: number;
    end_reason: ('all_racks_empty' | 'stalled' | 'time_up' | 'ended' | null);
    game_id: string;
    my_rack: (Array<TileOut> | null);
    my_seat: (number | null);
    pile_count: number;
    rules: GameRulesOut;
    seat: number;
    seats: Array<SeatOut>;
    status: 'active' | 'finished';
    table: Array<Array<TileOut>>;
    turn: number;
    turn_deadline: string;
    version: number;
};

