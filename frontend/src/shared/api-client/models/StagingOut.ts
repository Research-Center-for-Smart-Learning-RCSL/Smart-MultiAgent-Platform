/* generated using openapi-typescript-codegen -- do not edit */
/* istanbul ignore file */
/* tslint:disable */
/* eslint-disable */
import type { TileOut } from './TileOut';
/**
 * The arrangement of the player on turn, read only; never judged.
 */
export type StagingOut = {
    loose: Array<TileOut>;
    seat: number;
    sets: Array<Array<TileOut>>;
    structures?: Array<('lr' | 'tb' | null)>;
};

