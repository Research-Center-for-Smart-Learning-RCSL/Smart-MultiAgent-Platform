/* generated using openapi-typescript-codegen -- do not edit */
/* istanbul ignore file */
/* tslint:disable */
/* eslint-disable */
import type { SetOut } from './SetOut';
/**
 * One committed turn. A draw names no tile.
 */
export type MoveOut = {
    added: Array<SetOut>;
    automatic: boolean;
    kind: 'play' | 'draw' | 'pass';
    'n': number;
    penalty: boolean;
    placed: number;
    removed: Array<SetOut>;
    seat: number;
    turn: number;
};

