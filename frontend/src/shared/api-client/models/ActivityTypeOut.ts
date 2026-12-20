/* generated using openapi-typescript-codegen -- do not edit */
/* istanbul ignore file */
/* tslint:disable */
/* eslint-disable */
import type { ActivityTypeScope } from './ActivityTypeScope';
import type { ValidatorKind } from './ValidatorKind';
export type ActivityTypeOut = {
    created_at: (string | null);
    creativity_scoring?: (Record<string, any> | null);
    default_time_limit_minutes?: (number | null);
    echo_includes_content: boolean;
    expose_payload_to_agent: boolean;
    game_config?: (Record<string, any> | null);
    group_config?: (Record<string, any> | null);
    id: string;
    key: string;
    name: string;
    payload_schema: Record<string, any>;
    project_id: (string | null);
    retention_days: (number | null);
    scope: ActivityTypeScope;
    validator_config: Record<string, any>;
    validator_kind: ValidatorKind;
};

