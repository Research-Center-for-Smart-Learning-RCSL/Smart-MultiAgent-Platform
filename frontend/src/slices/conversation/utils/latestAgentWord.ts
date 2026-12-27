interface FeedMessage {
  sender_type: string
  sender_id?: string | null
  content_md: string
}

/** The most recent non-empty message one agent sent, or null. The game board pins the
 *  word of the agent that started the round, so players need not leave the board. */
export function latestAgentWord(messages: readonly FeedMessage[], agentId: string | null | undefined): string | null {
  if (!agentId) return null
  for (let i = messages.length - 1; i >= 0; i -= 1) {
    const m = messages[i]!
    if (m.sender_type === 'agent' && m.sender_id === agentId && m.content_md.trim()) return m.content_md.trim()
  }
  return null
}
