/* generated using openapi-typescript-codegen -- do not edit */
/* istanbul ignore file */
/* tslint:disable */
/* eslint-disable */
import type { TileOut } from './TileOut';
export type SeatOut = {
    is_agent?: boolean;
    is_guest: boolean;
    rack_count: number;
    seat: number;
    subject_id: string;
    tiles: Array<TileOut>;
};

