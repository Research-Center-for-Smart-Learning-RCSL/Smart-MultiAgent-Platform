// One participant's view of the room's game ([R30.50] to [R30.55]).
//
// Three things meet here and none belongs in a component: the server's answer (a
// query, because it is built for this viewer and goes stale the moment anyone moves),
// the arrangement being built for the next play (`gameStaging`, local until sent), and
// the turn clock, which the server resolves lazily on a read.
//
// WHEN THE ANSWER IS RE-READ
// The room broadcast is two ids and a version, never a rack, so every move by anyone
// ends in a re-read of this viewer's own view. The store keeps the newest version the
// room has announced; this composable compares it with the version it holds and
// refetches when it is behind, and again on a reconnect, because pub/sub does not
// replay a frame published while the socket was down (AC-10).
//
// An expired turn is passed by the server only when something reads the game, so a
// client whose clock reaches the deadline reads once, which is what makes the room
// see the automatic pass without a sweeper.
//
// LIVE STAGING ([R30.56])
// On their turn a player's arrangement is uploaded, debounced, so the room can watch
// it take shape. The upload is best-effort and carries only tiles the player put on
// the table; the others re-read on `activity.game.staged` and see it read only.

import {
  computed,
  onScopeDispose,
  ref,
  toValue,
  watch,
  type ComputedRef,
  type MaybeRefOrGetter,
  type Ref,
} from 'vue'
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import { ApiError } from '@shared/errors'
import { drawActivityGame, getActivityGame, playActivityGame, putActivityGameStaging } from '../api'
import { activityKeys } from '../queries'
import { useActivitiesStore } from '../stores/activities'
import type { GameState } from '../types'
import {
  addSelectedToSet,
  blocker,
  isChanged,
  newSetFromSelected,
  returnSelected,
  moveWithinSet,
  setStructure,
  stage,
  takeApart,
  takenApart,
  toggleSelected,
  toProposal,
  toStructures,
  type Staging,
  type Structure,
  type TileUnit,
} from './gameStaging'

/** Problem-type suffix to the locale key under `activities.game.error`. */
export const ERROR_KEYS: Readonly<Record<string, string>> = {
  'activities/game-version-conflict': 'versionConflict',
  'activities/game-not-your-turn': 'notYourTurn',
  'activities/game-finished': 'finished',
  'activities/game-unknown-tile': 'badArrangement',
  'activities/game-duplicate-tile': 'badArrangement',
  'activities/game-table-tile-removed': 'tableTileRemoved',
  'activities/game-no-tile-played': 'noTilePlayed',
  'activities/game-tile-not-in-rack': 'tileNotInRack',
  'activities/game-set-too-small': 'setTooSmall',
  'activities/game-set-too-large': 'setTooLarge',
  'activities/game-invalid-set': 'invalidSet',
  'activities/game-dismantle-limit': 'dismantleLimit',
  'activities/game-not-found': 'notFound',
  'activities/game-not-participant': 'notParticipant',
  'rate-limited': 'rateLimited',
}

const PROBLEM_BASE = '/problems/'

/** The locale key (under `activities.game.error`) for a failed move. */
export function gameErrorKey(err: unknown): string {
  if (!(err instanceof ApiError)) return 'generic'
  const at = err.type.indexOf(PROBLEM_BASE)
  const code = at >= 0 ? err.type.slice(at + PROBLEM_BASE.length) : err.type
  return ERROR_KEYS[code] ?? 'generic'
}

const TICK_MS = 1000
/** Quiet time before an arrangement is shown to the room: tiles move in bursts. */
export const STAGING_DEBOUNCE_MS = 600
/** At most one re-read per this window for another player's staging, however
 *  often it arrives: every watcher re-reads, so the room's load scales with it. */
export const STAGED_REREAD_MS = 1000
/** While a turn reads as expired but the server has not moved on, ask again, since
 *  this client's clock may be ahead of the server's. */
const EXPIRY_RETRY_MS = 3000
const EXPIRY_RETRY_LIMIT = 10

export interface UseGameStateOptions {
  chatroomId: MaybeRefOrGetter<string>
  /** The round in force; the game is not read while there is none. */
  activationId: MaybeRefOrGetter<string | null>
}

export interface UseGameState {
  state: ComputedRef<GameState | undefined>
  loading: ComputedRef<boolean>
  loadFailed: ComputedRef<boolean>
  reload: () => Promise<void>
  /** Null for someone with no seat, who sees the public view only. */
  staging: Ref<Staging | null>
  /** Face value of every tile this viewer can see. */
  faces: ComputedRef<ReadonlyMap<number, string>>
  seated: ComputedRef<boolean>
  myTurn: ComputedRef<boolean>
  /** Tiles may be moved around: it is this viewer's turn and nothing is in flight. */
  canArrange: ComputedRef<boolean>
  secondsLeft: ComputedRef<number | null>
  pending: Ref<boolean>
  /** Locale key under `activities.game.error`, or null. */
  errorKey: Ref<string | null>
  /** The set the server named as the one to blame, if it named one. */
  badSetIndex: Ref<number | null>
  /** True after this viewer's play broke a rule of the game and cost the turn. */
  penalised: Ref<boolean>
  /** True once, after this viewer's unsent arrangement was replaced by a newer table. */
  refreshedNotice: Ref<boolean>
  /** Why the staged table cannot be sent yet. */
  hint: ComputedRef<ReturnType<typeof blocker>>
  /** Sets of the server's table this arrangement takes apart. */
  takenApartCount: ComputedRef<number>
  /** The per-turn limit on that, or null when there is none. */
  maxTakenApart: ComputedRef<number | null>
  /** The arrangement of whoever is on turn, when that is not this viewer. */
  othersStaging: ComputedRef<GameState['staging'] | null>
  changed: ComputedRef<boolean>
  canPlay: ComputedRef<boolean>
  select: (tileId: number) => void
  newSet: () => void
  addToSet: (index: number) => void
  takeApartSet: (index: number) => void
  moveInSet: (index: number, from: number, to: number) => void
  /** Switch a staged set between side by side and stacked ([R30.55]). */
  restructure: (index: number, structure: Structure) => void
  /** Whether this game judges a component set's order and structure. */
  placement: ComputedRef<boolean>
  returnToHand: () => void
  resetTurn: () => void
  play: () => Promise<void>
  draw: () => Promise<void>
}

export function useGameState(options: UseGameStateOptions): UseGameState {
  const store = useActivitiesStore()
  const queryClient = useQueryClient()
  const chatroomId = (): string => toValue(options.chatroomId)

  const query = useQuery({
    queryKey: computed(() => activityKeys.game(chatroomId(), toValue(options.activationId))),
    queryFn: () => getActivityGame(chatroomId()),
    enabled: computed(() => toValue(options.activationId) !== null),
    // A missing game is an answer, not a blip worth retrying.
    retry: false,
    // The room's own events keep this fresh; a window refocus is the safety net.
    staleTime: 30_000,
  })

  const state = computed<GameState | undefined>(() => query.data.value)
  const loading = computed(() => query.isPending.value && query.fetchStatus.value !== 'idle')
  const loadFailed = computed(() => query.isError.value && state.value === undefined)
  async function reload(): Promise<void> {
    if (toValue(options.activationId) === null) return
    await query.refetch()
  }

  // The board closes when the round's activation ends; the result outlives it.
  watch(state, (game) => {
    if (game?.status !== 'finished' || !game.summary) return
    store.recordFinishedGame(chatroomId(), {
      activationId: game.activation_id,
      endReason: game.end_reason,
      summary: game.summary,
    })
  }, { immediate: true })

  // ---- re-reads ------------------------------------------------------------
  watch(
    () => store.getGameSignal(chatroomId()).seenVersion,
    (seen) => {
      const held = state.value?.version
      if (held !== undefined && seen > held) void reload()
    },
  )
  watch(
    () => store.getGameSignal(chatroomId()).refreshTick,
    (tick, previous) => {
      if (tick !== previous) void reload()
    },
  )
  // Leading and trailing: the first staging is read at once, anything arriving in the
  // window is read once at its end, and that read opens the next window.
  let stagedReread: ReturnType<typeof setTimeout> | undefined
  let stagedPending = false
  function openStagedWindow(): void {
    stagedReread = setTimeout(() => {
      stagedReread = undefined
      if (!stagedPending) return
      stagedPending = false
      if (myTurn.value) return
      void reload()
      openStagedWindow()
    }, STAGED_REREAD_MS)
  }
  watch(
    () => store.getGameSignal(chatroomId()).stagedTick,
    (tick, previous) => {
      // The player on turn already holds their own arrangement.
      if (tick === previous || myTurn.value) return
      if (stagedReread !== undefined) {
        stagedPending = true
        return
      }
      void reload()
      openStagedWindow()
    },
  )
  onScopeDispose(() => clearTimeout(stagedReread))

  // ---- the arrangement being built -----------------------------------------
  const staging = ref<Staging | null>(null)
  const refreshedNotice = ref(false)
  const errorKey = ref<string | null>(null)
  const badSetIndex = ref<number | null>(null)
  const penalised = ref(false)
  const pending = ref(false)
  // Set while this viewer's own request is the reason the version moved, so the
  // arrangement they just sent is not announced as a refresh from under them.
  let ownWrite = false

  const seated = computed(() => state.value?.my_seat != null)
  const myTurn = computed(() => {
    const game = state.value
    return !!game && game.status === 'active' && game.my_seat != null && game.seat === game.my_seat
  })
  const canArrange = computed(() => myTurn.value && !pending.value)

  function stageFromServer(game: GameState | undefined): Staging | null {
    if (!game || game.my_rack == null) return null
    return stage(
      game.table.map((set) => set.map((tile) => tile.id)),
      game.my_rack.map((tile) => tile.id),
      game.table_structures ?? [],
    )
  }

  watch(
    () => [state.value?.game_id, state.value?.version] as const,
    ([gameId, version], previous) => {
      const game = state.value
      const before = staging.value
      const sameGame = previous !== undefined && previous[0] === gameId
      // A re-read at the same version (focus, reconnect, someone's staging) changes
      // the data but not the table this arrangement is built on: keep the arrangement.
      if (sameGame && previous[1] === version && before) return
      const moved = sameGame && previous[1] !== version
      if (moved && !ownWrite && penalised.value) {
        // Someone else has moved since the refused play; the notice has had its turn.
        penalised.value = false
        errorKey.value = null
      }
      if (
        moved &&
        !ownWrite &&
        before &&
        game &&
        isChanged(
          before,
          game.table.map((set) => set.map((tile) => tile.id)),
          game.rules.unit,
          !!game.rules.placement,
          game.table_structures ?? [],
        )
      ) {
        refreshedNotice.value = true
      }
      ownWrite = false
      staging.value = stageFromServer(game)
      badSetIndex.value = null
    },
    { immediate: true },
  )

  const faces = computed<ReadonlyMap<number, string>>(() => {
    const map = new Map<number, string>()
    const game = state.value
    if (!game) return map
    for (const set of game.table) for (const tile of set) map.set(tile.id, tile.value)
    for (const tile of game.my_rack ?? []) map.set(tile.id, tile.value)
    return map
  })

  const minSetSize = computed(() => state.value?.rules.min_set_size ?? 2)
  const unit = computed<TileUnit>(() => state.value?.rules.unit ?? 'component')
  const placement = computed(() => !!state.value?.rules.placement)
  const serverTable = computed(() => (state.value?.table ?? []).map((set) => set.map((tile) => tile.id)))
  const serverStructures = computed(() => state.value?.table_structures ?? [])
  const takenApartCount = computed(() =>
    staging.value ? takenApart(staging.value, serverTable.value, unit.value) : 0,
  )
  const maxTakenApart = computed(() => state.value?.rules.max_dismantles_per_turn ?? null)
  const hint = computed(() =>
    staging.value
      ? blocker(staging.value, {
          minSetSize: minSetSize.value,
          maxTakenApart: maxTakenApart.value,
          takenApart: takenApartCount.value,
        })
      : null,
  )
  const othersStaging = computed(() => {
    const game = state.value
    if (!game?.staging || myTurn.value) return null
    return game.staging
  })
  const changed = computed(() => {
    const game = state.value
    return (
      !!staging.value &&
      !!game &&
      isChanged(staging.value, serverTable.value, unit.value, placement.value, serverStructures.value)
    )
  })
  const canPlay = computed(() => canArrange.value && !!staging.value && hint.value === null)

  function apply(change: (s: Staging) => Staging): void {
    if (!canArrange.value || !staging.value) return
    errorKey.value = null
    badSetIndex.value = null
    refreshedNotice.value = false
    staging.value = change(staging.value)
  }

  const select = (tileId: number): void => apply((s) => toggleSelected(s, tileId))
  const newSet = (): void => apply(newSetFromSelected)
  const addToSet = (index: number): void => apply((s) => addSelectedToSet(s, index))
  const takeApartSet = (index: number): void => apply((s) => takeApart(s, index))
  const moveInSet = (index: number, from: number, to: number): void =>
    apply((s) => moveWithinSet(s, index, from, to))
  const restructure = (index: number, structure: Structure): void => apply((s) => setStructure(s, index, structure))
  const returnToHand = (): void => apply(returnSelected)
  function resetTurn(): void {
    if (!canArrange.value) return
    errorKey.value = null
    badSetIndex.value = null
    staging.value = stageFromServer(state.value)
  }

  // ---- sending a move ------------------------------------------------------
  interface Sent {
    state: GameState
    /** Problem code of a rule broken by a play that still cost the turn. */
    rejected?: string | undefined
  }

  async function send(request: (game: GameState) => Promise<Sent>): Promise<void> {
    const game = state.value
    if (!game || pending.value) return
    pending.value = true
    errorKey.value = null
    badSetIndex.value = null
    penalised.value = false
    refreshedNotice.value = false
    // Taken before the request: the answer belongs to the round it was sent in.
    const key = activityKeys.game(chatroomId(), toValue(options.activationId))
    try {
      const next = await request(game)
      ownWrite = true
      queryClient.setQueryData(key, next.state)
      if (next.rejected !== undefined) {
        // The turn is over and the arrangement is gone with it, so there is no set
        // left to point at: the message names the rule and that a tile was drawn.
        errorKey.value = ERROR_KEYS[next.rejected] ?? 'generic'
        penalised.value = true
      }
    } catch (err) {
      errorKey.value = gameErrorKey(err)
      const blame = err instanceof ApiError ? err.extra.set_index : undefined
      badSetIndex.value = typeof blame === 'number' ? blame : null
      // A stale version means someone else moved first: the answer to "what is the
      // table now" is the server's, and the arrangement built on the old one is
      // replaced by the re-read, which says so.
      if (errorKey.value === 'versionConflict' || errorKey.value === 'notYourTurn') await reload()
    } finally {
      pending.value = false
    }
  }

  async function play(): Promise<void> {
    const s = staging.value
    if (!canPlay.value || !s) return
    await send(async (game) => {
      const outcome = await playActivityGame(
        chatroomId(),
        game.version,
        toProposal(s),
        toStructures(s, !!game.rules.placement),
      )
      return { state: outcome.state, rejected: outcome.rejection?.code }
    })
  }

  async function draw(): Promise<void> {
    if (!canArrange.value) return
    await send(async (game) => ({ state: await drawActivityGame(chatroomId(), game.version) }))
  }

  // ---- showing the room the arrangement --------------------------------------
  const stagingKey = (s: Staging): string =>
    JSON.stringify([s.sets, s.loose, toStructures(s, placement.value)])
  // What the room was last shown for this version; a fresh turn shows the table.
  let shownKey: string | null = null
  let shownTurn: string | null = null
  let stagingTimer: ReturnType<typeof setTimeout> | undefined
  watch(
    () => [staging.value, state.value?.game_id, state.value?.version, myTurn.value, pending.value] as const,
    ([s, gameId, version, mine, busy]) => {
      clearTimeout(stagingTimer)
      if (!s || version === undefined || !mine || busy) return
      // Versions restart with every round, so a turn is the game and its version.
      const turn = `${gameId}:${version}`
      if (shownTurn !== turn) {
        shownTurn = turn
        shownKey = stagingKey(stage(serverTable.value, [], serverStructures.value))
      }
      const key = stagingKey(s)
      if (key === shownKey) return
      stagingTimer = setTimeout(() => {
        shownKey = key
        putActivityGameStaging(
          chatroomId(),
          version,
          s.sets.map((set) => [...set]),
          [...s.loose],
          toStructures(s, placement.value),
        ).catch(() => {
          // Shown again with the next change; nothing the player can act on.
          shownKey = null
        })
      }, STAGING_DEBOUNCE_MS)
    },
  )
  onScopeDispose(() => clearTimeout(stagingTimer))

  // ---- the clock -----------------------------------------------------------
  const now = ref(Date.now())
  const timer = setInterval(() => {
    now.value = Date.now()
  }, TICK_MS)
  onScopeDispose(() => clearInterval(timer))

  const secondsLeft = computed<number | null>(() => {
    const game = state.value
    if (!game || game.status !== 'active') return null
    const left = Date.parse(game.turn_deadline) - now.value
    return Math.max(0, Math.ceil(left / 1000))
  })

  // Reading the game is what passes an expired turn on the server, so reach for it
  // once the clock runs out, and keep asking at a gentle pace in case this client's
  // clock is ahead of the server's. A new deadline means the turn moved on.
  let expiryRetries = 0
  let expiryTimer: ReturnType<typeof setTimeout> | undefined
  function armExpiry(): void {
    clearTimeout(expiryTimer)
    if (secondsLeft.value !== 0 || expiryRetries >= EXPIRY_RETRY_LIMIT) return
    expiryTimer = setTimeout(async () => {
      expiryRetries += 1
      await reload()
      armExpiry()
    }, expiryRetries === 0 ? TICK_MS : EXPIRY_RETRY_MS)
  }
  watch(
    () => [state.value?.turn_deadline, secondsLeft.value === 0] as const,
    ([deadline], previous) => {
      if (previous && previous[0] !== deadline) expiryRetries = 0
      armExpiry()
    },
    { immediate: true },
  )
  onScopeDispose(() => clearTimeout(expiryTimer))

  return {
    state,
    loading,
    loadFailed,
    reload,
    staging,
    faces,
    seated,
    myTurn,
    canArrange,
    secondsLeft,
    pending,
    errorKey,
    badSetIndex,
    penalised,
    refreshedNotice,
    hint,
    takenApartCount,
    maxTakenApart,
    othersStaging,
    changed,
    canPlay,
    select,
    newSet,
    addToSet,
    takeApartSet,
    moveInSet,
    restructure,
    placement,
    returnToHand,
    resetTurn,
    play,
    draw,
  }
}
