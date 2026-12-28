<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useMutation, useQuery } from '@tanstack/vue-query'
import { useForm } from 'vee-validate'
import { toTypedSchema } from '@shared/utils/zodTypedSchema'

import { ExclamationTriangleIcon } from '@heroicons/vue/24/outline'

import { SModal, SFormField, SInput, SSelect, SCheckbox, SButton, STextarea } from '@shared/ui'
import { useServerErrors, useToast } from '@shared/composables'
import { ApiError } from '@shared/errors'
import { agentsApi, agentKeys } from '@slices/agents'
import type {
  ActivityTypeIn,
  ActivityTypeOut,
  ActivityTypeUpdateIn,
  ValidatorKind,
} from '@shared/api-client'

import PayloadSchemaField from './PayloadSchemaField.vue'
import { usePolicyRefusal } from '../composables/usePolicyRefusal'
import {
  getActivityPolicy,
  listActivityValidators,
  registerActivityType,
  updateActivityType,
} from '../api'
import { activityKeys } from '../queries'
import {
  EXACT_MATCH_VALIDATOR_ID,
  RUBRIC_FIELDS,
  RUBRIC_MAX_CHARS,
  VALIDATOR_KINDS,
  activityTypeCreateSchema,
  assembleCreativityScoring,
  assembleValidatorConfig,
  usesMinFilled,
  type ActivityTypeCreateInput,
  type ValidatorKindOption,
} from '../types/schemas'

const props = defineProps<{
  projectId: string
  open: boolean
  editType?: ActivityTypeOut | null
  /** The project's usable set, so the key field can warn *before* submit that
   *  this key already names an opted-in platform type ([R30.02]). Passed down
   *  rather than re-fetched: the view that owns this modal already holds it. */
  existingTypes?: ActivityTypeOut[]
}>()
const emit = defineEmits<{ (e: 'close'): void; (e: 'created'): void; (e: 'updated'): void }>()

const { t } = useI18n()
const toast = useToast()

const isEdit = computed(() => !!props.editType)

// Rebuild the flat form fields from a stored type (edit pre-fill); the validator
// sub-fields are disassembled back out of validator_config.
function toFormValues(row: ActivityTypeOut | null): Partial<ActivityTypeCreateInput> {
  if (!row) {
    return {
      key: '',
      name: '',
      retention_days: null,
      default_time_limit_minutes: null,
      expose_payload_to_agent: true,
      echo_includes_content: false,
      payload_schema: { type: 'object', properties: {} },
      validator_kind: 'webhook',
      webhook_url: '',
      mcp_agent_id: '',
      mcp_binding_id: '',
      mcp_tool_name: '',
      in_process_validator_id: '',
      exact_match_field: '',
      exact_match_expected: '',
      exact_match_case_sensitive: false,
      filled_count_min: 0,
      quote_fields: [],
      scoring_enabled: false,
      judge_agent_id: '',
      rubric_flexibility: '',
      rubric_originality: '',
      rubric_convergence: '',
    }
  }
  const cfg = (row.validator_config ?? {}) as Record<string, unknown>
  const scoring = (row.creativity_scoring ?? null) as Record<string, unknown> | null
  const rubric = (scoring?.rubric ?? {}) as Record<string, unknown>
  const text = (v: unknown): string => (typeof v === 'string' ? v : '')
  return {
    key: row.key,
    name: row.name,
    retention_days: row.retention_days,
    default_time_limit_minutes: row.default_time_limit_minutes ?? null,
    expose_payload_to_agent: row.expose_payload_to_agent,
    echo_includes_content: row.echo_includes_content,
    payload_schema: row.payload_schema,
    validator_kind: row.validator_kind as ValidatorKindOption,
    webhook_url: typeof cfg.url === 'string' ? cfg.url : '',
    mcp_agent_id: typeof cfg.agent_id === 'string' ? cfg.agent_id : '',
    mcp_binding_id: typeof cfg.binding_id === 'string' ? cfg.binding_id : '',
    mcp_tool_name: typeof cfg.tool_name === 'string' ? cfg.tool_name : '',
    in_process_validator_id: typeof cfg.validator_id === 'string' ? cfg.validator_id : '',
    exact_match_field: typeof cfg.field === 'string' ? cfg.field : '',
    exact_match_expected: cfg.expected === undefined || cfg.expected === null ? '' : String(cfg.expected),
    exact_match_case_sensitive: cfg.case_sensitive === true,
    filled_count_min: typeof cfg.min_filled === 'number' ? cfg.min_filled : 0,
    quote_fields: Array.isArray(cfg.quote_fields)
      ? cfg.quote_fields.filter((n): n is string => typeof n === 'string')
      : [],
    scoring_enabled: scoring !== null,
    judge_agent_id: text(scoring?.judge_agent_id),
    rubric_flexibility: text(rubric.flexibility),
    rubric_originality: text(rubric.originality),
    rubric_convergence: text(rubric.convergence),
  }
}

const { handleSubmit, errors, defineField, resetForm, setErrors, setFieldError } =
  useForm<ActivityTypeCreateInput>({
    validationSchema: toTypedSchema(activityTypeCreateSchema),
    initialValues: toFormValues(null),
  })

const [key] = defineField('key')
const [name] = defineField('name')
const [retentionDays] = defineField('retention_days')
const [defaultTimeLimit] = defineField('default_time_limit_minutes')
const [exposePayloadToAgent] = defineField('expose_payload_to_agent')
const [echoIncludesContent] = defineField('echo_includes_content')
const [payloadSchema] = defineField('payload_schema')
const [validatorKind] = defineField('validator_kind')
const [webhookUrl] = defineField('webhook_url')
const [mcpAgentId] = defineField('mcp_agent_id')
const [mcpBindingId] = defineField('mcp_binding_id')
const [mcpToolName] = defineField('mcp_tool_name')
const [inProcessValidatorId] = defineField('in_process_validator_id')
const [exactMatchField] = defineField('exact_match_field')
const [exactMatchExpected] = defineField('exact_match_expected')
const [exactMatchCaseSensitive] = defineField('exact_match_case_sensitive')
const [filledCountMin] = defineField('filled_count_min')
const [scoringEnabled] = defineField('scoring_enabled')
const [judgeAgentId] = defineField('judge_agent_id')
const [rubricFlexibility] = defineField('rubric_flexibility')
const [rubricOriginality] = defineField('rubric_originality')
const [rubricConvergence] = defineField('rubric_convergence')
const rubricModels = {
  rubric_flexibility: rubricFlexibility,
  rubric_originality: rubricOriginality,
  rubric_convergence: rubricConvergence,
} as const

// i18n key of a raw-JSON parse error surfaced by PayloadSchemaField, or null.
// When set, it takes precedence over the field's own `schemaEmpty` message so a
// malformed raw value reads as a parse error rather than an empty schema.
const schemaParseError = ref<string | null>(null)
const payloadSchemaError = computed(() => {
  if (schemaParseError.value) return t(`activities.typeForm.${schemaParseError.value}`)
  return errors.value.payload_schema ? t('activities.typeForm.schemaEmpty') : ''
})

// SInput's model accepts `string | number` (not null); retention is nullable
// (blank = no cap). Bridge to '' for display; the field keeps storing number | null.
const retentionDisplay = computed<string | number>({
  get: () => retentionDays.value ?? '',
  set: (v) => {
    retentionDays.value = v === '' || v === null ? null : Number(v)
  },
})

const timeLimitDisplay = computed<string | number>({
  get: () => defaultTimeLimit.value ?? '',
  set: (v) => {
    defaultTimeLimit.value = v === '' || v === null ? null : Number(v)
  },
})

// First-party in-process validators are process-global; fetch them so the form can
// (a) gate the `in_process` kind on ≥1 being registered and (b) populate the picker.
const validatorsQuery = useQuery({
  queryKey: activityKeys.validators(),
  queryFn: () => listActivityValidators(),
})

const hasInProcessValidators = computed(() => (validatorsQuery.data.value ?? []).length > 0)

// Platform governance policy (R30.29): pre-fills the three governance fields and
// disables a locked one. The server re-checks on write and is authoritative —
// this exists so an owner is not asked to fill in a form that cannot be accepted.
const policyQuery = useQuery({
  queryKey: activityKeys.policy(),
  queryFn: () => getActivityPolicy(),
})

const policy = computed(() => policyQuery.data.value ?? null)

// The policy usually resolves *after* the modal's open-watch has already reset
// the form, so seeding has to happen in both places. `policyApplied` keeps it to
// once per open, so a late-arriving policy cannot overwrite what an owner has
// already typed.
const policyApplied = ref(false)

/** Seed the three governance fields for a *new* type. Editing never overwrites
 *  what the type already stores: a locked field is disabled instead, and a stored
 *  value that now violates the policy must stay visible so the owner can see what
 *  needs fixing. */
function applyPolicyDefaults(
  values: Partial<ActivityTypeCreateInput>,
): Partial<ActivityTypeCreateInput> {
  if (props.editType || !policy.value) return values
  policyApplied.value = true
  return {
    ...values,
    expose_payload_to_agent: policy.value.expose_payload_to_agent_default,
    echo_includes_content: policy.value.echo_includes_content_default,
    retention_days: policy.value.retention_days_default,
  }
}
/** Whether a locked switch should be disabled for the row being edited.
 *
 *  A lock disables the control while its value already complies — there is
 *  nothing to decide. It must NOT disable a stored value that breaches the lock:
 *  the owner is the only person who can bring that type back into compliance,
 *  and the facilitator's refusal message sends them here to do it. Disabling it
 *  strands the type permanently, because every save then resends the breaching
 *  value and `assert_allows` refuses it again. */
function lockDisables(locked: boolean | undefined, required: boolean, stored: boolean | undefined): boolean {
  if (locked !== true) return false
  if (!props.editType) return true
  return stored === required
}

const exposeLocked = computed(() =>
  lockDisables(
    policy.value?.expose_payload_to_agent_locked,
    policy.value?.expose_payload_to_agent_default === true,
    props.editType?.expose_payload_to_agent,
  ),
)
const echoLocked = computed(() =>
  lockDisables(
    policy.value?.echo_includes_content_locked,
    policy.value?.echo_includes_content_default === true,
    props.editType?.echo_includes_content,
  ),
)
const retentionMax = computed(() => policy.value?.retention_days_max ?? null)

const validatorKindOptions = computed(() =>
  VALIDATOR_KINDS.filter((k) => k !== 'in_process' || hasInProcessValidators.value).map((k) => ({
    value: k,
    label: t(`activities.typeForm.validatorKind.${k}`),
  })),
)

const validatorOptions = computed(() =>
  (validatorsQuery.data.value ?? []).map((v) => ({ value: v.id, label: v.title })),
)

const isExactMatch = computed(
  () => validatorKind.value === 'in_process' && inProcessValidatorId.value === EXACT_MATCH_VALIDATOR_ID,
)

const isFilledCount = computed(
  () => validatorKind.value === 'in_process' && usesMinFilled(inProcessValidatorId.value),
)

// Rendered as a text input, NOT type="number": SInput coerces a numeric input's
// value with `Number(target.value)`, and `Number('') === 0`, so clearing the box
// would emit 0 — silently turning the activity collect-only instead of raising a
// required error. `retention_days` escapes this because `emptyToNull` folds 0 to
// null, which is exactly what `min_filled` cannot do (0 is legal here).
// Same reasoning and same fix as SchemaForm.vue's number field.
const filledCountDisplay = computed<string | number>({
  get: () => filledCountMin.value ?? '',
  set: (v) => {
    filledCountMin.value = v === '' || v === null ? null : Number(v)
  },
})

// Two distinct failures reach this field; "required" would be wrong for the
// threshold-too-high case, which is the one an author is most likely to hit.
const filledCountError = computed(() => {
  const err = errors.value.filled_count_min
  if (!err) return ''
  return err === 'exceedsFieldCount'
    ? t('activities.typeForm.filledCountExceeds')
    : t('activities.typeForm.fieldRequired')
})

// Registering a key that already names an opted-in platform type is permitted
// ([R30.02]) — a project-scoped copy of a shipped example is a supported
// outcome — so this is a notice, never a validation error that blocks submit.
// The server repeats it authoritatively in the response, because this list can
// be stale; what it buys is telling the owner before they commit to the key.
const shadowsPlatformKey = computed(() => {
  if (isEdit.value) return false
  const typed = (key.value ?? '').trim()
  if (!typed) return false
  return (props.existingTypes ?? []).some((row) => row.scope === 'platform' && row.key === typed)
})

// The payload schema's property names — the fields an exact_match validator can
// compare against. Sourced from the same schema the builder is editing.
const schemaFieldOptions = computed(() => {
  const properties = (payloadSchema.value?.properties ?? {}) as Record<string, unknown>
  return Object.keys(properties).map((name) => ({ value: name, label: name }))
})

// --- MCP validator pickers (agent + hosted_mcp binding from the same project) ---
const agentsQuery = useQuery({
  queryKey: agentKeys.agents(props.projectId),
  queryFn: () => agentsApi.list(props.projectId),
  // The same project agents serve the MCP validator and the creativity judge.
  enabled: computed(() => validatorKind.value === 'mcp' || scoringEnabled.value === true),
})

const agentOptions = computed(() =>
  (agentsQuery.data.value ?? []).map((a) => ({ value: a.id, label: a.name })),
)

const toolsQuery = useQuery({
  queryKey: computed(() => agentKeys.tools(mcpAgentId.value)),
  queryFn: () => agentsApi.listTools(mcpAgentId.value),
  enabled: computed(() => validatorKind.value === 'mcp' && !!mcpAgentId.value),
})

const bindingOptions = computed(() =>
  (toolsQuery.data.value ?? [])
    .filter((tool) => tool.tool_type === 'hosted_mcp')
    .map((tool) => ({ value: tool.id, label: tool.display_name ?? tool.id })),
)

// Switching agents invalidates any binding chosen under the previous agent — but
// not during edit pre-fill, where agent and binding are hydrated together.
const hydrating = ref(false)
watch(mcpAgentId, () => {
  if (!hydrating.value) mcpBindingId.value = ''
})

// The game rules this form edits: placement ([R30.50], component games only) and
// agent seats ([R30.58], any game). Game types are installed from a course, not
// built here, so the switches exist only when editing a game type, and the rest of
// the stored game config is sent back untouched.
const gameConfig = computed(() => props.editType?.game_config ?? null)
const componentGame = computed(() => {
  const game = gameConfig.value
  return game && game.unit === 'component' ? game : null
})
const placement = ref(false)
// [R30.58]: whether the room creator may seat agents in this type's rounds.
const agentSeats = ref(false)

// The stored game config with the two switches applied. Off is sent as absent,
// which is how the server stores it.
function withGameSwitches(game: Record<string, unknown>): Record<string, unknown> {
  const { agent_seats: _stored, ...rest } = game
  return {
    ...rest,
    ...(componentGame.value ? { placement: placement.value } : {}),
    ...(agentSeats.value ? { agent_seats: true } : {}),
  }
}

// Sync the form to the target row each time the modal opens (create -> empty
// defaults, edit -> the row's disassembled fields). SchemaBuilder is remounted
// via :key so it re-seeds from the same row.
watch(
  () => props.open,
  (open) => {
    if (!open) return
    hydrating.value = true
    schemaParseError.value = null
    policyApplied.value = false
    resetForm({ values: applyPolicyDefaults(toFormValues(props.editType ?? null)) })
    placement.value = componentGame.value?.placement === true
    agentSeats.value = gameConfig.value?.agent_seats === true
    void nextTick(() => {
      hydrating.value = false
    })
  },
  { immediate: true },
)

// The policy usually resolves after the modal's open-watch has already reset the
// form. Seed the three governance fields directly rather than re-running
// resetForm: a late reset would wipe the key, name, and schema an owner has
// already typed. Once per open, so it cannot fight a manual edit either.
watch(
  () => policy.value,
  (p) => {
    if (!p || !props.open || props.editType || policyApplied.value) return
    policyApplied.value = true
    exposePayloadToAgent.value = p.expose_payload_to_agent_default
    echoIncludesContent.value = p.echo_includes_content_default
    retentionDays.value = p.retention_days_default
  },
)

const { applyServerErrors } = useServerErrors(setErrors)
const { isPolicyRefusal, refusedFieldLabel } = usePolicyRefusal()

/** Surface a platform-policy refusal on the field it names; true when handled.
 *
 *  Both mutations need this before their own 409 branch: `type-violates-policy`
 *  is a 409 too, so without it a policy refusal is reported as a duplicate key
 *  on create and as "this type is active" on edit — neither of which tells the
 *  owner what to change. */
function policyRefusal(err: unknown): boolean {
  if (!isPolicyRefusal(err)) return false
  const field = refusedFieldLabel(err)
  toast.error(
    field
      ? t('activities.typeForm.policyRefusedField', { field })
      : t('activities.typeForm.policyRefused'),
  )
  return true
}

const createMutation = useMutation({
  mutationFn: (body: ActivityTypeIn) => registerActivityType(props.projectId, body),
  onSuccess: (created) => {
    // The server's own answer, not the pre-submit notice: the types list this
    // component was handed can be stale, and the collision is worth stating
    // again at the moment it becomes real.
    if (created.shadowed_by_platform) {
      toast.warning(t('activities.typeForm.shadowsPlatformKeyToast', { key: created.key }))
    }
    resetForm()
    emit('created')
  },
  onError: (err) => {
    if (applyServerErrors(err)) return
    // Domain 409/422 arrive as a plain ApiError (no per-field payload), so map
    // them to the form ourselves rather than let them fall through unhandled.
    // The policy refusal is also a 409 and must be read before the key-conflict
    // branch, or an owner who exceeded the retention ceiling is told their key
    // is taken.
    if (policyRefusal(err)) return
    if (err instanceof ApiError && err.status === 409) {
      setFieldError('key', t('activities.typeForm.keyConflict'))
      return
    }
    if (err instanceof ApiError && err.status === 422) {
      toast.error(t('activities.typeForm.configRejected'))
      return
    }
    toast.error(t('activities.typeForm.createFailed'))
  },
})

const updateMutation = useMutation({
  mutationFn: (body: ActivityTypeUpdateIn) =>
    updateActivityType(props.projectId, props.editType!.id, body),
  onSuccess: () => {
    resetForm()
    emit('updated')
  },
  onError: (err) => {
    if (applyServerErrors(err)) return
    // Three different 409s reach here: the policy refusal, an active type, and
    // (from the shared handler) a key conflict. Check the policy first — it is
    // the only one that names a field the owner can act on.
    if (policyRefusal(err)) return
    // In edit mode a 409 means the type is active (a behavioral edit was blocked),
    // not a key conflict — surface the distinct reason.
    if (err instanceof ApiError && err.status === 409) {
      toast.error(t('activities.typeForm.activeConflict'))
      return
    }
    if (err instanceof ApiError && err.status === 422) {
      toast.error(t('activities.typeForm.configRejected'))
      return
    }
    toast.error(t('activities.typeForm.updateFailed'))
  },
})

const isPending = computed(
  () => createMutation.isPending.value || updateMutation.isPending.value,
)

const validatorHint = computed(() => {
  if (validatorKind.value === 'webhook') return t('activities.typeForm.webhookHint')
  if (validatorKind.value === 'mcp') return t('activities.typeForm.mcpHint')
  return t('activities.typeForm.inProcessHint')
})

const onSubmit = handleSubmit((formValues) => {
  const shared = {
    name: formValues.name,
    payload_schema: formValues.payload_schema,
    validator_kind: formValues.validator_kind as ValidatorKind,
    validator_config: assembleValidatorConfig(formValues),
    retention_days: formValues.retention_days,
    default_time_limit_minutes: formValues.default_time_limit_minutes,
    expose_payload_to_agent: formValues.expose_payload_to_agent,
    echo_includes_content: formValues.echo_includes_content,
    creativity_scoring: assembleCreativityScoring(formValues),
  }
  if (isEdit.value && props.editType) {
    // `group_config` is round-tripped, not edited here. The PATCH body is a
    // FULL editable representation -- the backend diffs it against the stored
    // row -- so a field this form does not resubmit is a field it clears. This
    // form has no group-consent control, and omitting the value would turn a
    // group-submittable type individual-only on an unrelated rename, and bump
    // its version (a behavioural change) while a round is live.
    // Sent only when switched: the server keeps an omitted game config as stored.
    const game = gameConfig.value
    const placementChanged = componentGame.value !== null && (game?.placement === true) !== placement.value
    const agentSeatsChanged = game !== null && (game.agent_seats === true) !== agentSeats.value
    const gameChange =
      game && (placementChanged || agentSeatsChanged)
        ? { game_config: withGameSwitches(game) }
        : {}
    updateMutation.mutate({ ...shared, group_config: props.editType.group_config ?? null, ...gameChange })
    return
  }
  createMutation.mutate({ key: formValues.key, ...shared })
})

function onClose(): void {
  resetForm()
  emit('close')
}
</script>

<template>
  <SModal
    :open="props.open"
    :title="isEdit ? t('activities.typeForm.editTitle') : t('activities.typeForm.title')"
    size="lg"
    @close="onClose"
  >
    <form
      id="activity-type-form"
      class="flex flex-col gap-4"
      @submit.prevent="onSubmit"
    >
      <p class="text-sm text-[var(--color-muted)]">
        {{ t('activities.typeForm.intro') }}
      </p>

      <SFormField
        :label="t('activities.typeForm.key')"
        name="key"
        :error="errors.key ?? ''"
        :help="t('activities.typeForm.keyHelp')"
        required
      >
        <SInput
          v-model="key"
          :placeholder="t('activities.typeForm.keyPlaceholder')"
          :error="!!errors.key"
          :disabled="isEdit"
          data-testid="type-key"
        />
      </SFormField>

      <div
        v-if="shadowsPlatformKey"
        class="flex gap-2 rounded-md border border-[var(--color-warning)] p-3"
        role="note"
        data-testid="type-shadows-platform-key"
      >
        <ExclamationTriangleIcon class="w-5 h-5 shrink-0 text-[var(--color-warning)]" />
        <p class="text-sm text-[var(--color-fg)]">
          {{ t('activities.typeForm.shadowsPlatformKey') }}
        </p>
      </div>

      <SFormField
        :label="t('activities.typeForm.name')"
        name="name"
        :error="errors.name ?? ''"
        :help="t('activities.typeForm.nameHelp')"
        required
      >
        <SInput
          v-model="name"
          :error="!!errors.name"
          data-testid="type-name"
        />
      </SFormField>

      <SFormField
        :label="t('activities.typeForm.retentionDays')"
        name="retention_days"
        :error="errors.retention_days ?? ''"
        :help="retentionMax !== null
          ? t('activities.typeForm.retentionCapped', { max: retentionMax })
          : t('activities.typeForm.retentionHelp')"
      >
        <SInput
          v-model="retentionDisplay"
          type="number"
          min="1"
          :max="retentionMax ?? undefined"
        />
      </SFormField>

      <SFormField
        :label="t('activities.typeForm.defaultTimeLimit')"
        name="default_time_limit_minutes"
        :error="errors.default_time_limit_minutes ? t('activities.typeForm.defaultTimeLimitInvalid') : ''"
        :help="t('activities.typeForm.defaultTimeLimitHelp')"
      >
        <SInput
          v-model="timeLimitDisplay"
          type="number"
          min="1"
          max="180"
          :error="!!errors.default_time_limit_minutes"
          data-testid="type-default-time-limit"
        />
      </SFormField>

      <SFormField
        :label="t('activities.typeForm.exposePayloadToAgent')"
        name="expose_payload_to_agent"
        :help="exposeLocked
          ? t('activities.typeForm.lockedByPolicy')
          : t('activities.typeForm.exposePayloadToAgentHelp')"
      >
        <SCheckbox
          v-model="exposePayloadToAgent"
          :disabled="exposeLocked"
          data-testid="type-expose-payload-to-agent"
        >
          {{ t('activities.typeForm.exposePayloadToAgentLabel') }}
        </SCheckbox>
      </SFormField>

      <SFormField
        :label="t('activities.typeForm.echoIncludesContent')"
        name="echo_includes_content"
        :help="echoLocked
          ? t('activities.typeForm.lockedByPolicy')
          : t('activities.typeForm.echoIncludesContentHelp')"
      >
        <SCheckbox
          v-model="echoIncludesContent"
          :disabled="echoLocked"
          data-testid="type-echo-includes-content"
        >
          {{ t('activities.typeForm.echoIncludesContentLabel') }}
        </SCheckbox>
      </SFormField>

      <SFormField
        :label="t('activities.typeForm.payloadSchema')"
        name="payload_schema"
        :error="payloadSchemaError"
        :help="t('activities.typeForm.payloadSchemaHelp')"
        required
      >
        <PayloadSchemaField
          :key="`${props.editType?.id ?? 'new'}:${String(props.open)}`"
          :initial="props.editType?.payload_schema ?? null"
          @update:model-value="(s) => (payloadSchema = s)"
          @update:parse-error="(e) => (schemaParseError = e)"
        />
      </SFormField>

      <SFormField
        :label="t('activities.typeForm.validator')"
        name="validator_kind"
        :error="errors.validator_kind ?? ''"
        :help="validatorHint"
        required
      >
        <SSelect
          v-model="validatorKind"
          :options="validatorKindOptions"
          data-testid="type-validator"
        />
      </SFormField>

      <SFormField
        v-if="validatorKind === 'webhook'"
        :label="t('activities.typeForm.webhookUrl')"
        name="webhook_url"
        :error="errors.webhook_url ? t('activities.typeForm.fieldRequired') : ''"
        :help="t('activities.typeForm.webhookUrlHelp')"
        required
      >
        <SInput
          v-model="webhookUrl"
          :placeholder="t('activities.typeForm.webhookUrlPlaceholder')"
          :error="!!errors.webhook_url"
          data-testid="type-webhook-url"
        />
      </SFormField>

      <template v-if="validatorKind === 'mcp'">
        <SFormField
          :label="t('activities.typeForm.mcpAgent')"
          name="mcp_agent_id"
          :error="errors.mcp_agent_id ? t('activities.typeForm.fieldRequired') : ''"
          :help="t('activities.typeForm.mcpAgentHelp')"
          required
        >
          <SSelect
            v-model="mcpAgentId"
            :options="agentOptions"
            :placeholder="t('activities.typeForm.agentPlaceholder')"
            data-testid="type-mcp-agent"
          />
        </SFormField>

        <SFormField
          :label="t('activities.typeForm.mcpBinding')"
          name="mcp_binding_id"
          :error="errors.mcp_binding_id ? t('activities.typeForm.fieldRequired') : ''"
          :help="!mcpAgentId
            ? t('activities.typeForm.mcpBindingSelectAgentFirst')
            : t('activities.typeForm.mcpBindingHelp')"
          required
        >
          <SSelect
            v-model="mcpBindingId"
            :options="bindingOptions"
            :disabled="!mcpAgentId"
            :placeholder="t('activities.typeForm.mcpBindingPlaceholder')"
          />
        </SFormField>

        <SFormField
          :label="t('activities.typeForm.mcpToolName')"
          name="mcp_tool_name"
          :error="errors.mcp_tool_name ? t('activities.typeForm.fieldRequired') : ''"
          :help="t('activities.typeForm.mcpToolNameHelp')"
          required
        >
          <SInput
            v-model="mcpToolName"
            :placeholder="t('activities.typeForm.mcpToolNamePlaceholder')"
            :error="!!errors.mcp_tool_name"
          />
        </SFormField>
      </template>

      <template v-if="validatorKind === 'in_process'">
        <SFormField
          :label="t('activities.typeForm.inProcessValidator')"
          name="in_process_validator_id"
          :error="errors.in_process_validator_id ? t('activities.typeForm.fieldRequired') : ''"
          :help="t('activities.typeForm.inProcessValidatorHelp')"
          required
        >
          <SSelect
            v-model="inProcessValidatorId"
            :options="validatorOptions"
            :placeholder="t('activities.typeForm.inProcessValidatorPlaceholder')"
            data-testid="type-in-process-validator"
          />
        </SFormField>

        <template v-if="isExactMatch">
          <SFormField
            :label="t('activities.typeForm.exactMatchField')"
            name="exact_match_field"
            :error="errors.exact_match_field ? t('activities.typeForm.fieldRequired') : ''"
            :help="t('activities.typeForm.exactMatchFieldHelp')"
            required
          >
            <SSelect
              v-model="exactMatchField"
              :options="schemaFieldOptions"
              :placeholder="t('activities.typeForm.exactMatchFieldPlaceholder')"
              data-testid="type-exact-match-field"
            />
          </SFormField>

          <SFormField
            :label="t('activities.typeForm.exactMatchExpected')"
            name="exact_match_expected"
            :error="errors.exact_match_expected ? t('activities.typeForm.fieldRequired') : ''"
            :help="t('activities.typeForm.exactMatchExpectedHelp')"
            required
          >
            <SInput
              v-model="exactMatchExpected"
              :error="!!errors.exact_match_expected"
              data-testid="type-exact-match-expected"
            />
          </SFormField>

          <SFormField
            :label="t('activities.typeForm.exactMatchCaseSensitivity')"
            name="exact_match_case_sensitive"
          >
            <SCheckbox v-model="exactMatchCaseSensitive">
              {{ t('activities.typeForm.exactMatchCaseSensitive') }}
            </SCheckbox>
          </SFormField>
        </template>

        <SFormField
          v-if="isFilledCount"
          :label="t('activities.typeForm.filledCountMin')"
          name="filled_count_min"
          :error="filledCountError"
          :help="t('activities.typeForm.filledCountMinHelp')"
          required
        >
          <SInput
            v-model="filledCountDisplay"
            :error="!!errors.filled_count_min"
            data-testid="type-filled-count-min"
          />
        </SFormField>
      </template>

      <SFormField
        v-if="componentGame"
        :label="t('activities.typeForm.placement')"
        name="game_placement"
        :help="t('activities.typeForm.placementHelp')"
      >
        <SCheckbox
          v-model="placement"
          data-testid="type-game-placement"
        >
          {{ t('activities.typeForm.placementLabel') }}
        </SCheckbox>
      </SFormField>

      <SFormField
        v-if="gameConfig"
        :label="t('activities.typeForm.agentSeats')"
        name="game_agent_seats"
        :help="t('activities.typeForm.agentSeatsHelp')"
      >
        <SCheckbox
          v-model="agentSeats"
          data-testid="type-game-agent-seats"
        >
          {{ t('activities.typeForm.agentSeatsLabel') }}
        </SCheckbox>
      </SFormField>

      <SFormField
        :label="t('activities.typeForm.scoring')"
        name="scoring_enabled"
        :help="t('activities.typeForm.scoringHelp')"
      >
        <SCheckbox
          v-model="scoringEnabled"
          data-testid="type-scoring-enabled"
        >
          {{ t('activities.typeForm.scoringLabel') }}
        </SCheckbox>
      </SFormField>

      <template v-if="scoringEnabled">
        <SFormField
          :label="t('activities.typeForm.judgeAgent')"
          name="judge_agent_id"
          :error="errors.judge_agent_id ? t('activities.typeForm.fieldRequired') : ''"
          :help="t('activities.typeForm.judgeAgentHelp')"
          required
        >
          <SSelect
            v-model="judgeAgentId"
            :options="agentOptions"
            :placeholder="t('activities.typeForm.agentPlaceholder')"
            data-testid="type-judge-agent"
          />
        </SFormField>

        <SFormField
          v-for="field in RUBRIC_FIELDS"
          :key="field"
          :label="t(`activities.typeForm.rubric.${field}`)"
          :name="field"
          :error="errors[field] ? t('activities.typeForm.fieldRequired') : ''"
          :help="t(`activities.typeForm.rubricHelp.${field}`, { max: RUBRIC_MAX_CHARS })"
          required
        >
          <STextarea
            :id="field"
            v-model="rubricModels[field].value"
            :rows="3"
            :maxlength="RUBRIC_MAX_CHARS"
            :error="!!errors[field]"
            :data-testid="`type-${field}`"
          />
        </SFormField>
      </template>
    </form>

    <template #footer>
      <div class="flex justify-end gap-3">
        <SButton
          variant="secondary"
          @click="onClose"
        >
          {{ t('app.cancel') }}
        </SButton>
        <SButton
          variant="primary"
          type="submit"
          form="activity-type-form"
          :loading="isPending"
        >
          {{ isEdit ? t('activities.typeForm.saveChanges') : t('activities.typeForm.submit') }}
        </SButton>
      </div>
    </template>
  </SModal>
</template>
