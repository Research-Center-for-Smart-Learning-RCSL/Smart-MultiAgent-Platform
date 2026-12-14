/* generated using openapi-typescript-codegen -- do not edit */
/* istanbul ignore file */
/* tslint:disable */
/* eslint-disable */
import type { ValidatorKind } from './ValidatorKind';
export type ActivityTypeIn = {
    creativity_scoring?: (Record<string, any> | null);
    default_time_limit_minutes?: (number | null);
    echo_includes_content?: boolean;
    expose_payload_to_agent?: boolean;
    game_config?: (Record<string, any> | null);
    group_config?: (Record<string, any> | null);
    key: string;
    name: string;
    payload_schema: Record<string, any>;
    retention_days?: (number | null);
    validator_config?: Record<string, any>;
    validator_kind: ValidatorKind;
};

