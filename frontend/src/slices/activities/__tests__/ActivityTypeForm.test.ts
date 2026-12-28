// AC-3 (webhook create), AC-4 (mcp sub-form), AC-5 (409 surfaced on the form),
// plus the in-process-validators feature: the in_process kind is gated on ≥1
// registered validator and the exact_match sub-form assembles its config. The api
// + agents slice are mocked.

import { describe, expect, it, vi, beforeEach } from 'vitest'
import { flushPromises } from '@vue/test-utils'

import type * as AgentsSlice from '@slices/agents'
import { renderView } from '../../../../tests/utils'
import ActivityTypeForm from '../components/ActivityTypeForm.vue'
import {
  activityTypeCreateSchema,
  assembleCreativityScoring,
  assembleValidatorConfig,
} from '../types/schemas'

const registerMock = vi.hoisted(() => vi.fn())
const updateMock = vi.hoisted(() => vi.fn())
const listValidatorsMock = vi.hoisted(() => vi.fn())
const policyMock = vi.hoisted(() => vi.fn())
vi.mock('../api', () => ({
  registerActivityType: registerMock,
  updateActivityType: updateMock,
  listActivityValidators: listValidatorsMock,
  getActivityPolicy: policyMock,
}))

const toastErrorMock = vi.hoisted(() => vi.fn())
const toastWarningMock = vi.hoisted(() => vi.fn())
vi.mock('vue-sonner', () => ({
  toast: {
    success: vi.fn(),
    error: toastErrorMock,
    warning: toastWarningMock,
    info: vi.fn(),
  },
}))

vi.mock('@slices/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof AgentsSlice>()),
  agentsApi: {
    list: vi.fn().mockResolvedValue([{ id: 'a1', name: 'Agent 1' }]),
    listTools: vi.fn().mockResolvedValue([
      { id: 'b1', tool_type: 'hosted_mcp', display_name: 'Binding 1' },
      { id: 'b2', tool_type: 'hosted_web_search', display_name: 'Not a binding' },
    ]),
  },
  agentKeys: {
    agents: (projectId: string) => ['agents', 'list', projectId],
    tools: (agentId: string) => ['agents', 'tools', agentId],
  },
}))

async function mountForm() {
  return renderView(ActivityTypeForm, { props: { projectId: 'p1', open: true } })
}

async function fillValidWebhook(wrapper: Awaited<ReturnType<typeof mountForm>>) {
  await wrapper.find('[data-testid="type-key"]').setValue('quiz')
  await wrapper.find('[data-testid="type-name"]').setValue('Quiz')
  await wrapper.find('[data-testid="schema-field-name"]').setValue('answer')
  await wrapper.find('[data-testid="type-webhook-url"]').setValue('https://x.test/score')
}

const EDIT_TYPE = {
  id: 't1',
  project_id: 'p1',
  key: 'quiz',
  name: 'Quiz',
  payload_schema: { type: 'object', properties: { answer: { type: 'string' } }, required: ['answer'] },
  validator_kind: 'webhook',
  validator_config: { url: 'https://x.test/score' },
  retention_days: 7,
  expose_payload_to_agent: true,
  echo_includes_content: false,
  created_at: null,
}

beforeEach(() => {
  registerMock.mockReset()
  updateMock.mockReset()
  listValidatorsMock.mockReset()
  listValidatorsMock.mockResolvedValue([{ id: 'exact_match', title: 'Exact match' }])
  toastErrorMock.mockReset()
  toastWarningMock.mockReset()
  policyMock.mockReset()
  // Default: no platform policy saved, so nothing is locked or pre-filled — the
  // behavior every pre-existing test here was written against.
  policyMock.mockResolvedValue({
    expose_payload_to_agent_default: true,
    expose_payload_to_agent_locked: false,
    echo_includes_content_default: false,
    echo_includes_content_locked: false,
    retention_days_default: null,
    retention_days_max: null,
  })
})

describe('ActivityTypeForm', () => {
  it('hides in_process when no validator is registered (AC-4)', async () => {
    listValidatorsMock.mockResolvedValue([])
    const wrapper = await mountForm()
    await flushPromises()
    const values = wrapper
      .find('[data-testid="type-validator"]')
      .findAll('option')
      .map((o) => o.attributes('value'))
    expect(values).toContain('webhook')
    expect(values).toContain('mcp')
    expect(values).not.toContain('in_process')
  })

  it('offers in_process once a validator is registered (AC-4)', async () => {
    const wrapper = await mountForm()
    await flushPromises()
    const values = wrapper
      .find('[data-testid="type-validator"]')
      .findAll('option')
      .map((o) => o.attributes('value'))
    expect(values).toContain('in_process')
  })

  it('assembles the exact_match validator_config from the sub-form (AC-2, AC-4)', async () => {
    registerMock.mockResolvedValue({ id: 't1' })
    const wrapper = await mountForm()
    await flushPromises()

    await wrapper.find('[data-testid="type-key"]').setValue('quiz')
    await wrapper.find('[data-testid="type-name"]').setValue('Quiz')
    await wrapper.find('[data-testid="schema-field-name"]').setValue('answer')
    await wrapper.find('[data-testid="type-validator"]').setValue('in_process')
    await wrapper.find('[data-testid="type-in-process-validator"]').setValue('exact_match')
    // The field picker sources its options from the schema built above.
    await wrapper.find('[data-testid="type-exact-match-field"]').setValue('answer')
    await wrapper.find('[data-testid="type-exact-match-expected"]').setValue('42')

    await wrapper.find('form').trigger('submit')

    await vi.waitFor(() => expect(registerMock).toHaveBeenCalled())
    expect(registerMock).toHaveBeenCalledWith(
      'p1',
      expect.objectContaining({
        validator_kind: 'in_process',
        validator_config: {
          validator_id: 'exact_match',
          field: 'answer',
          expected: '42',
          case_sensitive: false,
        },
      }),
    )
  })

  it('assembles the filled_count validator_config from the sub-form (AC-6)', async () => {
    listValidatorsMock.mockResolvedValue([
      { id: 'exact_match', title: 'Exact match' },
      { id: 'filled_count', title: 'Filled count' },
    ])
    registerMock.mockResolvedValue({ id: 't1' })
    const wrapper = await mountForm()
    await flushPromises()

    await wrapper.find('[data-testid="type-key"]').setValue('mandala-9grid')
    await wrapper.find('[data-testid="type-name"]').setValue('Mandala')
    await wrapper.find('[data-testid="schema-field-name"]').setValue('center')
    await wrapper.find('[data-testid="type-validator"]').setValue('in_process')
    await wrapper.find('[data-testid="type-in-process-validator"]').setValue('filled_count')
    // One declared field here, so 1 is the highest threshold that can ever be met
    // (a higher one is rejected by its own test below).
    await wrapper.find('[data-testid="type-filled-count-min"]').setValue('1')

    await wrapper.find('form').trigger('submit')

    await vi.waitFor(() => expect(registerMock).toHaveBeenCalled())
    expect(registerMock).toHaveBeenCalledWith(
      'p1',
      expect.objectContaining({
        validator_kind: 'in_process',
        validator_config: { validator_id: 'filled_count', min_filled: 1 },
      }),
    )
  })

  it('keeps min_filled 0 rather than folding it to a blank (AC-4, AC-6)', async () => {
    listValidatorsMock.mockResolvedValue([{ id: 'filled_count', title: 'Filled count' }])
    registerMock.mockResolvedValue({ id: 't1' })
    const wrapper = await mountForm()
    await flushPromises()

    await wrapper.find('[data-testid="type-key"]').setValue('open-ended')
    await wrapper.find('[data-testid="type-name"]').setValue('Open ended')
    await wrapper.find('[data-testid="schema-field-name"]').setValue('idea')
    await wrapper.find('[data-testid="type-validator"]').setValue('in_process')
    await wrapper.find('[data-testid="type-in-process-validator"]').setValue('filled_count')
    await wrapper.find('[data-testid="type-filled-count-min"]').setValue('0')

    await wrapper.find('form').trigger('submit')

    await vi.waitFor(() => expect(registerMock).toHaveBeenCalled())
    expect(registerMock).toHaveBeenCalledWith(
      'p1',
      expect.objectContaining({
        validator_config: { validator_id: 'filled_count', min_filled: 0 },
      }),
    )
  })

  it('treats a cleared min_filled box as missing, not as 0', async () => {
    // SInput coerces a type="number" value with Number(), and Number('') === 0,
    // so a numeric input would silently submit min_filled: 0 — turning the
    // activity collect-only when the author only meant to retype the value.
    listValidatorsMock.mockResolvedValue([{ id: 'filled_count', title: 'Filled count' }])
    registerMock.mockResolvedValue({ id: 't1' })
    const wrapper = await mountForm()
    await flushPromises()

    await wrapper.find('[data-testid="type-key"]').setValue('open-ended')
    await wrapper.find('[data-testid="type-name"]').setValue('Open ended')
    await wrapper.find('[data-testid="schema-field-name"]').setValue('idea')
    await wrapper.find('[data-testid="type-validator"]').setValue('in_process')
    await wrapper.find('[data-testid="type-in-process-validator"]').setValue('filled_count')
    await wrapper.find('[data-testid="type-filled-count-min"]').setValue('4')
    await wrapper.find('[data-testid="type-filled-count-min"]').setValue('')

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(registerMock).not.toHaveBeenCalled()
  })

  it('rejects a min_filled higher than the number of submission fields', async () => {
    listValidatorsMock.mockResolvedValue([{ id: 'filled_count', title: 'Filled count' }])
    registerMock.mockResolvedValue({ id: 't1' })
    const wrapper = await mountForm()
    await flushPromises()

    await wrapper.find('[data-testid="type-key"]').setValue('impossible')
    await wrapper.find('[data-testid="type-name"]').setValue('Impossible')
    await wrapper.find('[data-testid="schema-field-name"]').setValue('only_field')
    await wrapper.find('[data-testid="type-validator"]').setValue('in_process')
    await wrapper.find('[data-testid="type-in-process-validator"]').setValue('filled_count')
    // One declared field, threshold of 5: no submission could ever score valid.
    await wrapper.find('[data-testid="type-filled-count-min"]').setValue('5')

    await wrapper.find('form').trigger('submit')

    await vi.waitFor(() =>
      expect(wrapper.text()).toContain('activities.typeForm.filledCountExceeds'),
    )
    expect(registerMock).not.toHaveBeenCalled()
  })

  it('disables a governance field the platform policy locks (AC-11)', async () => {
    policyMock.mockResolvedValue({
      expose_payload_to_agent_default: false,
      expose_payload_to_agent_locked: true,
      echo_includes_content_default: false,
      echo_includes_content_locked: false,
      retention_days_default: null,
      retention_days_max: null,
    })
    const wrapper = await mountForm()
    await flushPromises()

    // SCheckbox puts the testid on its <label> root; the control is inside.
    const expose = wrapper.find('[data-testid="type-expose-payload-to-agent"] input')
      .element as HTMLInputElement
    const echo = wrapper.find('[data-testid="type-echo-includes-content"] input')
      .element as HTMLInputElement
    expect(expose.disabled).toBe(true)
    // Only the locked one is disabled.
    expect(echo.disabled).toBe(false)
    expect(wrapper.text()).toContain('activities.typeForm.lockedByPolicy')
  })

  it('pre-fills a new type from the policy defaults, unlocked (AC-11)', async () => {
    policyMock.mockResolvedValue({
      expose_payload_to_agent_default: false,
      expose_payload_to_agent_locked: false,
      echo_includes_content_default: true,
      echo_includes_content_locked: false,
      retention_days_default: 30,
      retention_days_max: null,
    })
    const wrapper = await mountForm()
    await flushPromises()

    // SCheckbox puts the testid on its <label> root; the control is inside.
    const expose = wrapper.find('[data-testid="type-expose-payload-to-agent"] input')
      .element as HTMLInputElement
    // Pre-filled from the default, but still editable: an unlocked field is a
    // suggestion, not a constraint.
    expect(expose.checked).toBe(false)
    expect(expose.disabled).toBe(false)
  })

  describe('platform policy refusal', () => {
    async function policyError(field?: string) {
      const { ApiError } = await import('@shared/errors')
      return new ApiError({
        type: 'https://smap.invalid/problems/activities/type-violates-policy',
        title: 'This activity type conflicts with the platform activity policy',
        status: 409,
        detail: 'platform policy caps retention_days at 30',
        ...(field !== undefined && { field }),
      })
    }

    it('names the refused setting instead of blaming the key (create)', async () => {
      // The regression: `type-violates-policy` is a 409, and the create handler's
      // 409 branch assumed key conflict — so an owner who exceeded the retention
      // ceiling was told "this key is already in use".
      registerMock.mockRejectedValue(await policyError('retention_days'))
      const wrapper = await mountForm()
      await flushPromises()
      await fillValidWebhook(wrapper)

      await wrapper.find('form').trigger('submit')
      await vi.waitFor(() => expect(toastErrorMock).toHaveBeenCalled())

      expect(toastErrorMock.mock.calls.map((c) => c[0])).toContain(
        'activities.typeForm.policyRefusedField',
      )
      expect(wrapper.text()).not.toContain('activities.typeForm.keyConflict')
    })

    it('names the refused setting instead of blaming an active room (edit)', async () => {
      updateMock.mockRejectedValue(await policyError('expose_payload_to_agent'))
      const wrapper = await renderView(ActivityTypeForm, {
        props: { projectId: 'p1', open: true, editType: EDIT_TYPE },
      })
      await flushPromises()

      await wrapper.find('form').trigger('submit')
      await vi.waitFor(() => expect(toastErrorMock).toHaveBeenCalled())

      const messages = toastErrorMock.mock.calls.map((c) => c[0])
      expect(messages).toContain('activities.typeForm.policyRefusedField')
      expect(messages).not.toContain('activities.typeForm.activeConflict')
    })

    it('falls back to the field-less message when no field is named', async () => {
      registerMock.mockRejectedValue(await policyError())
      const wrapper = await mountForm()
      await flushPromises()
      await fillValidWebhook(wrapper)

      await wrapper.find('form').trigger('submit')
      await vi.waitFor(() => expect(toastErrorMock).toHaveBeenCalled())

      expect(toastErrorMock.mock.calls.map((c) => c[0])).toContain(
        'activities.typeForm.policyRefused',
      )
    })

    it('still reports a real key conflict as one', async () => {
      const { ApiError } = await import('@shared/errors')
      registerMock.mockRejectedValue(
        new ApiError({
          type: 'https://smap.invalid/problems/activities/type-key-conflict',
          title: 'That key is taken',
          status: 409,
        }),
      )
      const wrapper = await mountForm()
      await flushPromises()
      await fillValidWebhook(wrapper)

      await wrapper.find('form').trigger('submit')
      await vi.waitFor(() => expect(wrapper.text()).toContain('activities.typeForm.keyConflict'))
    })
  })

  it('keeps a locked switch editable when the stored value breaches it', async () => {
    // The regression: `exposeLocked` read the policy alone, so an existing type
    // whose stored value the policy now forbids opened with a checked, DISABLED
    // box. The owner is the only person who can fix it — and the facilitator's
    // refusal message tells them to — but every save resent the breaching value
    // and was refused again, stranding the type for good.
    policyMock.mockResolvedValue({
      expose_payload_to_agent_default: false,
      expose_payload_to_agent_locked: true,
      echo_includes_content_default: false,
      echo_includes_content_locked: true,
      retention_days_default: null,
      retention_days_max: null,
    })
    const wrapper = await renderView(ActivityTypeForm, {
      props: { projectId: 'p1', open: true, editType: EDIT_TYPE },
    })
    await flushPromises()

    const expose = wrapper.find('[data-testid="type-expose-payload-to-agent"] input')
      .element as HTMLInputElement
    const echo = wrapper.find('[data-testid="type-echo-includes-content"] input')
      .element as HTMLInputElement
    // Stored true, policy demands false: this is the one the owner must change.
    expect(expose.checked).toBe(true)
    expect(expose.disabled).toBe(false)
    // Stored false and the policy demands false: nothing to decide, stays locked.
    expect(echo.disabled).toBe(true)
  })

  it('still disables a locked switch on a new type', async () => {
    policyMock.mockResolvedValue({
      expose_payload_to_agent_default: false,
      expose_payload_to_agent_locked: true,
      echo_includes_content_default: false,
      echo_includes_content_locked: false,
      retention_days_default: null,
      retention_days_max: null,
    })
    const wrapper = await mountForm()
    await flushPromises()

    const expose = wrapper.find('[data-testid="type-expose-payload-to-agent"] input')
      .element as HTMLInputElement
    expect(expose.disabled).toBe(true)
  })

  it('leaves a permissive policy alone (AC-7)', async () => {
    const wrapper = await mountForm()
    await flushPromises()

    // SCheckbox puts the testid on its <label> root; the control is inside.
    const expose = wrapper.find('[data-testid="type-expose-payload-to-agent"] input')
      .element as HTMLInputElement
    expect(expose.disabled).toBe(false)
    expect(wrapper.text()).not.toContain('activities.typeForm.lockedByPolicy')
  })

  it('shows the min_filled input only for filled_count (AC-6)', async () => {
    listValidatorsMock.mockResolvedValue([
      { id: 'exact_match', title: 'Exact match' },
      { id: 'filled_count', title: 'Filled count' },
    ])
    const wrapper = await mountForm()
    await flushPromises()

    await wrapper.find('[data-testid="type-validator"]').setValue('in_process')
    await wrapper.find('[data-testid="type-in-process-validator"]').setValue('exact_match')
    expect(wrapper.find('[data-testid="type-filled-count-min"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="type-exact-match-field"]').exists()).toBe(true)

    await wrapper.find('[data-testid="type-in-process-validator"]').setValue('filled_count')
    expect(wrapper.find('[data-testid="type-filled-count-min"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="type-exact-match-field"]').exists()).toBe(false)
  })

  it('offers the same min_filled sub-form for filled_count_coverage', async () => {
    // The two share one config contract on the backend, so a picker entry whose
    // config the form cannot produce would 422 on every save.
    listValidatorsMock.mockResolvedValue([
      { id: 'filled_count', title: 'Filled count' },
      { id: 'filled_count_coverage', title: 'Filled count with field coverage' },
    ])
    registerMock.mockResolvedValue({ id: 't1' })
    const wrapper = await mountForm()
    await flushPromises()

    await wrapper.find('[data-testid="type-validator"]').setValue('in_process')
    await wrapper.find('[data-testid="type-in-process-validator"]').setValue('filled_count_coverage')
    expect(wrapper.find('[data-testid="type-filled-count-min"]').exists()).toBe(true)

    await wrapper.find('[data-testid="type-key"]').setValue('coverage-type')
    await wrapper.find('[data-testid="type-name"]').setValue('Coverage')
    await wrapper.find('[data-testid="schema-field-name"]').setValue('idea')
    await wrapper.find('[data-testid="type-filled-count-min"]').setValue('1')
    await wrapper.find('form').trigger('submit')

    await vi.waitFor(() => expect(registerMock).toHaveBeenCalled())
    expect(registerMock).toHaveBeenCalledWith(
      'p1',
      expect.objectContaining({
        validator_config: { validator_id: 'filled_count_coverage', min_filled: 1 },
      }),
    )
  })

  it('swaps the sub-form between webhook and mcp (AC-3, AC-4)', async () => {
    const wrapper = await mountForm()
    expect(wrapper.find('[data-testid="type-webhook-url"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="type-mcp-agent"]').exists()).toBe(false)

    await wrapper.find('[data-testid="type-validator"]').setValue('mcp')
    expect(wrapper.find('[data-testid="type-webhook-url"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="type-mcp-agent"]').exists()).toBe(true)
  })

  it('defaults agent visibility on and participant visibility off (agent-visibility follow-up)', async () => {
    registerMock.mockResolvedValue({ id: 't1' })
    const wrapper = await mountForm()
    await fillValidWebhook(wrapper)

    await wrapper.find('form').trigger('submit')

    await vi.waitFor(() => expect(registerMock).toHaveBeenCalled())
    expect(registerMock).toHaveBeenCalledWith(
      'p1',
      expect.objectContaining({ expose_payload_to_agent: true, echo_includes_content: false }),
    )
  })

  it('submits toggled agent/participant visibility (agent-visibility follow-up)', async () => {
    registerMock.mockResolvedValue({ id: 't1' })
    const wrapper = await mountForm()
    await fillValidWebhook(wrapper)

    await wrapper
      .find('[data-testid="type-expose-payload-to-agent"] input[type="checkbox"]')
      .trigger('change')
    await wrapper
      .find('[data-testid="type-echo-includes-content"] input[type="checkbox"]')
      .trigger('change')
    await wrapper.find('form').trigger('submit')

    await vi.waitFor(() => expect(registerMock).toHaveBeenCalled())
    expect(registerMock).toHaveBeenCalledWith(
      'p1',
      expect.objectContaining({ expose_payload_to_agent: false, echo_includes_content: true }),
    )
  })

  it('pre-fills agent/participant visibility from the row in edit mode (agent-visibility follow-up)', async () => {
    const wrapper = await renderView(ActivityTypeForm, {
      props: {
        projectId: 'p1',
        open: true,
        editType: { ...EDIT_TYPE, expose_payload_to_agent: false, echo_includes_content: true },
      },
    })
    await flushPromises()

    const exposeInput = wrapper.find(
      '[data-testid="type-expose-payload-to-agent"] input[type="checkbox"]',
    ).element as HTMLInputElement
    const echoInput = wrapper.find(
      '[data-testid="type-echo-includes-content"] input[type="checkbox"]',
    ).element as HTMLInputElement
    expect(exposeInput.checked).toBe(false)
    expect(echoInput.checked).toBe(true)
  })

  it('registers a webhook type with the assembled body (AC-3)', async () => {
    registerMock.mockResolvedValue({ id: 't1' })
    const wrapper = await mountForm()
    await fillValidWebhook(wrapper)

    await wrapper.find('form').trigger('submit')

    // vee-validate's handleSubmit resolves across several ticks; poll rather than
    // assert on the next tick (mirrors AgentToolsView.test).
    await vi.waitFor(() => expect(registerMock).toHaveBeenCalled())
    expect(registerMock).toHaveBeenCalledWith(
      'p1',
      expect.objectContaining({
        key: 'quiz',
        name: 'Quiz',
        validator_kind: 'webhook',
        validator_config: { url: 'https://x.test/score' },
        payload_schema: expect.objectContaining({
          type: 'object',
          properties: { answer: { type: 'string' } },
        }),
      }),
    )
    await flushPromises()
    expect(wrapper.emitted('created')).toBeTruthy()
  })

  it('registers a nested payload_schema authored in raw mode (AC-1)', async () => {
    registerMock.mockResolvedValue({ id: 't1' })
    const wrapper = await mountForm()
    await flushPromises()

    await wrapper.find('[data-testid="type-key"]').setValue('survey')
    await wrapper.find('[data-testid="type-name"]').setValue('Survey')
    await wrapper.find('[data-testid="type-webhook-url"]').setValue('https://x.test/score')

    // The raw editor produces a nested schema the flat builder can't express;
    // it reaches the form through the same update:model-value the builder uses.
    const nested = {
      type: 'object',
      properties: { profile: { type: 'object', properties: { age: { type: 'integer' } } } },
    }
    wrapper.findComponent({ name: 'PayloadSchemaField' }).vm.$emit('update:modelValue', nested)
    await flushPromises()

    await wrapper.find('form').trigger('submit')

    await vi.waitFor(() => expect(registerMock).toHaveBeenCalled())
    expect(registerMock).toHaveBeenCalledWith(
      'p1',
      expect.objectContaining({ key: 'survey', payload_schema: nested }),
    )
  })

  it('pre-fills from the row and submits a keyless PATCH in edit mode (AC-1)', async () => {
    updateMock.mockResolvedValue({ id: 't1' })
    const wrapper = await renderView(ActivityTypeForm, {
      props: { projectId: 'p1', open: true, editType: EDIT_TYPE },
    })
    await flushPromises()

    const keyField = wrapper.find('[data-testid="type-key"]')
    expect((keyField.element as HTMLInputElement).value).toBe('quiz')
    expect(keyField.attributes('disabled')).toBeDefined() // key is immutable on edit
    expect((wrapper.find('[data-testid="type-name"]').element as HTMLInputElement).value).toBe('Quiz')
    // SchemaBuilder rehydrated the stored field from validator/payload schema.
    expect((wrapper.find('[data-testid="schema-field-name"]').element as HTMLInputElement).value).toBe(
      'answer',
    )

    await wrapper.find('[data-testid="type-name"]').setValue('Quiz v2')
    await wrapper.find('form').trigger('submit')

    await vi.waitFor(() => expect(updateMock).toHaveBeenCalled())
    expect(updateMock).toHaveBeenCalledWith(
      'p1',
      't1',
      expect.objectContaining({
        name: 'Quiz v2',
        validator_kind: 'webhook',
        validator_config: { url: 'https://x.test/score' },
        payload_schema: expect.objectContaining({ properties: { answer: { type: 'string' } } }),
      }),
    )
    expect(updateMock.mock.calls[0][2]).not.toHaveProperty('key')
    expect(registerMock).not.toHaveBeenCalled()
    await flushPromises()
    expect(wrapper.emitted('updated')).toBeTruthy()
  })

  describe('default time limit (phase 4 AC-8)', () => {
    it.each([
      { typed: '5', sent: 5 },
      { typed: '', sent: null },
    ])('sends $sent on create when the field reads "$typed"', async ({ typed, sent }) => {
      registerMock.mockResolvedValue({ id: 't1', key: 'quiz', shadowed_by_platform: false })
      const wrapper = await mountForm()
      await flushPromises()
      await fillValidWebhook(wrapper)
      await wrapper.find('[data-testid="type-default-time-limit"]').setValue(typed)

      await wrapper.find('form').trigger('submit')

      await vi.waitFor(() => expect(registerMock).toHaveBeenCalled())
      expect(registerMock.mock.calls[0][1]).toHaveProperty('default_time_limit_minutes', sent)
    })

    it('refuses a limit above 180 minutes', async () => {
      const wrapper = await mountForm()
      await flushPromises()
      await fillValidWebhook(wrapper)
      await wrapper.find('[data-testid="type-default-time-limit"]').setValue('181')

      await wrapper.find('form').trigger('submit')

      await vi.waitFor(() =>
        expect(wrapper.text()).toContain('activities.typeForm.defaultTimeLimitInvalid'),
      )
      expect(registerMock).not.toHaveBeenCalled()
    })

    it('pre-fills the stored default on edit and sends the edited value', async () => {
      updateMock.mockResolvedValue({ id: 't1' })
      const wrapper = await renderView(ActivityTypeForm, {
        props: { projectId: 'p1', open: true, editType: { ...EDIT_TYPE, default_time_limit_minutes: 5 } },
      })
      await flushPromises()

      const field = wrapper.find('[data-testid="type-default-time-limit"]')
      expect((field.element as HTMLInputElement).value).toBe('5')
      await field.setValue('8')
      await wrapper.find('form').trigger('submit')

      await vi.waitFor(() => expect(updateMock).toHaveBeenCalled())
      expect(updateMock.mock.calls[0][2]).toHaveProperty('default_time_limit_minutes', 8)
    })

    it('sends null on edit when the stored type has no default, rather than omitting it', async () => {
      updateMock.mockResolvedValue({ id: 't1' })
      const wrapper = await renderView(ActivityTypeForm, {
        props: { projectId: 'p1', open: true, editType: EDIT_TYPE },
      })
      await flushPromises()
      expect((wrapper.find('[data-testid="type-default-time-limit"]').element as HTMLInputElement).value).toBe('')

      await wrapper.find('form').trigger('submit')

      await vi.waitFor(() => expect(updateMock).toHaveBeenCalled())
      expect(updateMock.mock.calls[0][2]).toHaveProperty('default_time_limit_minutes', null)
    })
  })

  it('round-trips group_config on an edit rather than clearing it', async () => {
    // The PATCH body is a FULL editable representation, so a field this form
    // does not resubmit is a field it clears. This form has no group-consent
    // control, so renaming a group-submittable type would otherwise turn it
    // individual-only -- and, because the consent fraction is a behavioural
    // field, bump its version and be refused outright while a round is live.
    updateMock.mockResolvedValue({ id: 't1' })
    const consent = { consent: { numerator: 2, denominator: 3 } }
    const wrapper = await renderView(ActivityTypeForm, {
      props: { projectId: 'p1', open: true, editType: { ...EDIT_TYPE, group_config: consent } },
    })
    await flushPromises()

    await wrapper.find('[data-testid="type-name"]').setValue('Shared case v2')
    await wrapper.find('form').trigger('submit')

    await vi.waitFor(() => expect(updateMock).toHaveBeenCalled())
    expect(updateMock.mock.calls[0][2]).toMatchObject({ group_config: consent })
  })

  // M6: the form has no quote_fields control, so an edit must carry the stored
  // value through rather than clear it.
  const COVERAGE_TYPE = {
    ...EDIT_TYPE,
    payload_schema: {
      type: 'object',
      properties: { target: { type: 'string' }, why: { type: 'string' } },
      required: [],
    },
    validator_kind: 'in_process',
    validator_config: {
      validator_id: 'filled_count_coverage',
      min_filled: 1,
      quote_fields: ['target'],
    },
  }

  it('round-trips quote_fields on an edit rather than clearing it', async () => {
    listValidatorsMock.mockResolvedValue([
      { id: 'filled_count_coverage', title: 'Filled count with field coverage' },
    ])
    updateMock.mockResolvedValue({ id: 't1' })
    const wrapper = await renderView(ActivityTypeForm, {
      props: { projectId: 'p1', open: true, editType: COVERAGE_TYPE },
    })
    await flushPromises()

    await wrapper.find('[data-testid="type-name"]').setValue('CRAT v2')
    await wrapper.find('form').trigger('submit')

    await vi.waitFor(() => expect(updateMock).toHaveBeenCalled())
    expect(updateMock.mock.calls[0][2].validator_config).toEqual({
      validator_id: 'filled_count_coverage',
      min_filled: 1,
      quote_fields: ['target'],
    })
  })

  it('drops a quoted field the schema no longer declares as text', async () => {
    const config = assembleValidatorConfig({
      ...activityTypeCreateSchema.parse({
        key: 'k',
        name: 'n',
        payload_schema: { type: 'object', properties: { why: { type: 'string' }, n: { type: 'integer' } } },
        validator_kind: 'in_process',
        in_process_validator_id: 'filled_count_coverage',
        filled_count_min: 1,
        quote_fields: ['target', 'n', 'why'],
      }),
    })
    expect(config).toEqual({ validator_id: 'filled_count_coverage', min_filled: 1, quote_fields: ['why'] })
  })

  it('sends a null group_config for a type that never had one', async () => {
    updateMock.mockResolvedValue({ id: 't1' })
    const wrapper = await renderView(ActivityTypeForm, {
      props: { projectId: 'p1', open: true, editType: EDIT_TYPE },
    })
    await flushPromises()

    await wrapper.find('[data-testid="type-name"]').setValue('Quiz v2')
    await wrapper.find('form').trigger('submit')

    await vi.waitFor(() => expect(updateMock).toHaveBeenCalled())
    expect(updateMock.mock.calls[0][2].group_config).toBeNull()
  })
})

// Research data integrity spec, section 5 (Creativity scoring) and AC-18.
describe('ActivityTypeForm — creativity scoring', () => {
  const SCORING = {
    judge_agent_id: 'a1',
    rubric: { flexibility: 'many kinds', originality: 'rare', convergence: 'usable' },
  }

  async function enableScoring(wrapper: Awaited<ReturnType<typeof mountForm>>) {
    await wrapper.find('[data-testid="type-scoring-enabled"] input[type="checkbox"]').trigger('change')
    await flushPromises()
  }

  it('sends no scoring for a type that does not enable it', async () => {
    registerMock.mockResolvedValue({ id: 't1' })
    const wrapper = await mountForm()
    await fillValidWebhook(wrapper)
    expect(wrapper.find('[data-testid="type-judge-agent"]').exists()).toBe(false)

    await wrapper.find('form').trigger('submit')

    await vi.waitFor(() => expect(registerMock).toHaveBeenCalled())
    expect(registerMock.mock.calls[0][1].creativity_scoring).toBeNull()
  })

  it('assembles the judge and the three rubric texts', async () => {
    registerMock.mockResolvedValue({ id: 't1' })
    const wrapper = await mountForm()
    await fillValidWebhook(wrapper)
    await enableScoring(wrapper)

    await wrapper.find('[data-testid="type-judge-agent"]').setValue('a1')
    await wrapper.find('[data-testid="type-rubric_flexibility"]').setValue('many kinds')
    await wrapper.find('[data-testid="type-rubric_originality"]').setValue('rare')
    await wrapper.find('[data-testid="type-rubric_convergence"]').setValue('usable')
    await wrapper.find('form').trigger('submit')

    await vi.waitFor(() => expect(registerMock).toHaveBeenCalled())
    expect(registerMock.mock.calls[0][1].creativity_scoring).toEqual(SCORING)
  })

  it('refuses to submit scoring without a rubric', async () => {
    const wrapper = await mountForm()
    await fillValidWebhook(wrapper)
    await enableScoring(wrapper)
    await wrapper.find('[data-testid="type-judge-agent"]').setValue('a1')

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(registerMock).not.toHaveBeenCalled()
  })

  it('round-trips the stored scoring on an unrelated edit', async () => {
    // The PATCH body is a full representation: an edit that omitted it would
    // turn scoring off, and bump the version, on a rename.
    updateMock.mockResolvedValue({ id: 't1' })
    const wrapper = await renderView(ActivityTypeForm, {
      props: { projectId: 'p1', open: true, editType: { ...EDIT_TYPE, creativity_scoring: SCORING } },
    })
    await flushPromises()

    await wrapper.find('[data-testid="type-name"]').setValue('Quiz v2')
    await wrapper.find('form').trigger('submit')

    await vi.waitFor(() => expect(updateMock).toHaveBeenCalled())
    expect(updateMock.mock.calls[0][2].creativity_scoring).toEqual(SCORING)
  })

  it('turns scoring off with an explicit null', () => {
    const values = activityTypeCreateSchema.parse({
      key: 'k',
      name: 'n',
      payload_schema: { type: 'object', properties: { a: { type: 'string' } } },
      validator_kind: 'webhook',
      webhook_url: 'https://x.test',
      scoring_enabled: false,
      judge_agent_id: 'a1',
    })
    expect(assembleCreativityScoring(values)).toBeNull()
  })
})

describe('ActivityTypeForm — cross-scope key collision (AC-1)', () => {
  // Registering a key that already names an opted-in platform type is permitted
  // ([R30.02]) — it gives the owner an editable copy of a shipped example. What
  // must not happen is that they only find out later, from a workflow rule
  // firing twice.
  const PLATFORM_ROW = {
    id: 'at_platform',
    project_id: null,
    scope: 'platform',
    key: 'mandala-9grid',
    name: 'Mandala',
    payload_schema: { type: 'object', properties: {} },
    validator_kind: 'in_process',
    validator_config: {},
    retention_days: null,
    expose_payload_to_agent: true,
    echo_includes_content: false,
    created_at: null,
  }

  async function mountWith(existingTypes: unknown[]) {
    return renderView(ActivityTypeForm, {
      props: { projectId: 'p1', open: true, existingTypes },
    })
  }

  it('warns before submit when the typed key names an enabled platform example', async () => {
    const wrapper = await mountWith([PLATFORM_ROW])
    await flushPromises()

    expect(wrapper.find('[data-testid="type-shadows-platform-key"]').exists()).toBe(false)

    await wrapper.find('[data-testid="type-key"]').setValue('mandala-9grid')
    await flushPromises()

    expect(wrapper.find('[data-testid="type-shadows-platform-key"]').exists()).toBe(true)
  })

  it('does not warn for a key the project merely owns already', async () => {
    // That case is a real 409 the server refuses, and it is the key field's own
    // error — conflating the two would tell an owner a permitted act is blocked.
    const wrapper = await mountWith([{ ...PLATFORM_ROW, scope: 'project', project_id: 'p1' }])
    await flushPromises()

    await wrapper.find('[data-testid="type-key"]').setValue('mandala-9grid')
    await flushPromises()

    expect(wrapper.find('[data-testid="type-shadows-platform-key"]').exists()).toBe(false)
  })

  it('does not warn for an unrelated key', async () => {
    const wrapper = await mountWith([PLATFORM_ROW])
    await flushPromises()

    await wrapper.find('[data-testid="type-key"]').setValue('something-else')
    await flushPromises()

    expect(wrapper.find('[data-testid="type-shadows-platform-key"]').exists()).toBe(false)
  })

  it('never blocks the submit — the collision is permitted, not refused', async () => {
    registerMock.mockResolvedValue({ id: 't1', key: 'mandala-9grid', shadowed_by_platform: true })
    const wrapper = await mountWith([PLATFORM_ROW])
    await flushPromises()

    await wrapper.find('[data-testid="type-key"]').setValue('mandala-9grid')
    await wrapper.find('[data-testid="type-name"]').setValue('Mandala')
    await wrapper.find('[data-testid="schema-field-name"]').setValue('answer')
    await wrapper.find('[data-testid="type-webhook-url"]').setValue('https://x.test/score')
    await wrapper.find('form').trigger('submit')

    await vi.waitFor(() => expect(registerMock).toHaveBeenCalled())
    await flushPromises()
    expect(wrapper.emitted('created')).toBeTruthy()
    // The server's own answer is repeated, because the list above can be stale.
    expect(toastWarningMock).toHaveBeenCalled()
  })

  it('stays quiet when the server reports no collision', async () => {
    registerMock.mockResolvedValue({ id: 't1', key: 'quiz', shadowed_by_platform: false })
    const wrapper = await mountWith([])
    await flushPromises()

    await fillValidWebhook(wrapper)
    await wrapper.find('form').trigger('submit')

    await vi.waitFor(() => expect(registerMock).toHaveBeenCalled())
    await flushPromises()
    expect(toastWarningMock).not.toHaveBeenCalled()
  })
})

describe('ActivityTypeForm — component placement (Chinese Rummy phase 3, AC-6)', () => {
  const GAME = { unit: 'component', min_set_size: 2, turn_seconds: 180, lexicon: 'components' }

  async function mountEdit(gameConfig: Record<string, unknown> | null) {
    updateMock.mockResolvedValue({ id: 't1' })
    const wrapper = await renderView(ActivityTypeForm, {
      props: { projectId: 'p1', open: true, editType: { ...EDIT_TYPE, game_config: gameConfig } },
    })
    await flushPromises()
    return wrapper
  }

  async function submit(wrapper: Awaited<ReturnType<typeof mountEdit>>) {
    await wrapper.find('form').trigger('submit')
    await vi.waitFor(() => expect(updateMock).toHaveBeenCalled())
    return updateMock.mock.calls[0][2]
  }

  it('offers the switch only on a component game', async () => {
    expect((await mountEdit(GAME)).find('[data-testid="type-game-placement"]').exists()).toBe(true)
    expect(
      (await mountEdit({ ...GAME, unit: 'character' })).find('[data-testid="type-game-placement"]').exists(),
    ).toBe(false)
    expect((await mountEdit(null)).find('[data-testid="type-game-placement"]').exists()).toBe(false)
  })

  it('reads the stored setting', async () => {
    const box = (await mountEdit({ ...GAME, placement: true })).find(
      '[data-testid="type-game-placement"] input[type="checkbox"]',
    )
    expect((box.element as HTMLInputElement).checked).toBe(true)
  })

  it('sends the whole game config with the switch flipped, and leaves it alone otherwise', async () => {
    const wrapper = await mountEdit(GAME)
    await wrapper.find('[data-testid="type-game-placement"] input[type="checkbox"]').trigger('change')
    await flushPromises()
    expect((await submit(wrapper)).game_config).toEqual({ ...GAME, placement: true })

    updateMock.mockReset()
    const untouched = await mountEdit({ ...GAME, placement: true })
    expect(await submit(untouched)).not.toHaveProperty('game_config')
  })
})

describe('ActivityTypeForm — agent seats (Chinese Rummy phase 4, AC-1)', () => {
  const GAME = { unit: 'character', min_set_size: 2, turn_seconds: 180, lexicon: 'characters' }

  async function mountEdit(gameConfig: Record<string, unknown> | null) {
    updateMock.mockResolvedValue({ id: 't1' })
    const wrapper = await renderView(ActivityTypeForm, {
      props: { projectId: 'p1', open: true, editType: { ...EDIT_TYPE, game_config: gameConfig } },
    })
    await flushPromises()
    return wrapper
  }

  async function submit(wrapper: Awaited<ReturnType<typeof mountEdit>>) {
    await wrapper.find('form').trigger('submit')
    await vi.waitFor(() => expect(updateMock).toHaveBeenCalled())
    return updateMock.mock.calls[0][2]
  }

  const BOX = '[data-testid="type-game-agent-seats"] input[type="checkbox"]'

  it('offers the switch on any game type and on nothing else', async () => {
    expect((await mountEdit(GAME)).find(BOX).exists()).toBe(true)
    expect((await mountEdit({ ...GAME, unit: 'component' })).find(BOX).exists()).toBe(true)
    expect((await mountEdit(null)).find(BOX).exists()).toBe(false)
  })

  it('turns agent seats on and off, sending the rest of the config as stored', async () => {
    const on = await mountEdit(GAME)
    await on.find(BOX).trigger('change')
    await flushPromises()
    expect((await submit(on)).game_config).toEqual({ ...GAME, agent_seats: true })

    updateMock.mockReset()
    const off = await mountEdit({ ...GAME, agent_seats: true })
    expect((off.find(BOX).element as HTMLInputElement).checked).toBe(true)
    await off.find(BOX).trigger('change')
    await flushPromises()
    expect((await submit(off)).game_config).toEqual(GAME)

    updateMock.mockReset()
    expect(await submit(await mountEdit({ ...GAME, agent_seats: true }))).not.toHaveProperty('game_config')
  })
})
