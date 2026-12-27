/* generated using openapi-typescript-codegen -- do not edit */
/* istanbul ignore file */
/* tslint:disable */
/* eslint-disable */
/**
 * The rules in force, which participants are shown ([R30.50]).
 */
export type GameRulesOut = {
    max_dismantles: (number | null);
    max_dismantles_per_turn?: (number | null);
    min_set_size: number;
    placement?: boolean;
    turn_seconds: number;
    unit: 'component' | 'character';
};

