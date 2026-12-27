// Keeps a game's result readable after its round ends ([R30.56]).
//
// The board records a finished game it is showing, but the board closes the moment
// the round's activation ends, which is usually before it has read the finished
// state: a round the teacher or the clock ends mid-game finishes its game in that
// same request. So the host re-reads the game once when the activation goes away.
// The server still answers for the room's latest activation after it has ended.

import { toValue, watch, type MaybeRefOrGetter } from 'vue'
import { useQueryClient } from '@tanstack/vue-query'
import { getActivityGame } from '../api'
import { activityKeys } from '../queries'
import { useActivitiesStore } from '../stores/activities'
import { readGameRules, type ActivationView } from '../types'

export function useLastGameResult(chatroomId: MaybeRefOrGetter<string>): void {
  const store = useActivitiesStore()
  const queryClient = useQueryClient()

  async function keep(roomId: string, ended: ActivationView): Promise<void> {
    if (store.getFinishedGame(roomId)?.activationId === ended.id) return
    try {
      const game = await queryClient.fetchQuery({
        queryKey: activityKeys.game(roomId, ended.id),
        queryFn: () => getActivityGame(roomId),
        staleTime: 0,
      })
      if (game.activation_id !== ended.id || game.status !== 'finished' || !game.summary) return
      // A round that started while this read was in flight owns the tab now.
      if (store.getActivation(roomId)) return
      store.recordFinishedGame(roomId, {
        activationId: game.activation_id,
        endReason: game.end_reason,
        summary: game.summary,
      })
    } catch {
      // No game for that round, or the read failed: the tab simply shows no result.
    }
  }

  watch(
    () => [toValue(chatroomId), store.getActivation(toValue(chatroomId))] as const,
    ([roomId, now], [roomBefore, before]) => {
      if (roomId !== roomBefore || now || !before) return
      // A type known not to be a game has nothing to keep; an unknown one is asked.
      if (before.activityType && readGameRules(before.activityType) === null) return
      void keep(roomId, before)
    },
  )
}
