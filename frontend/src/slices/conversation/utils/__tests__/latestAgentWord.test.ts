import { describe, expect, it } from 'vitest'
import { latestAgentWord } from '../latestAgentWord'

const msg = (sender_type: string, sender_id: string | null, content_md: string) => ({ sender_type, sender_id, content_md })

describe('latestAgentWord', () => {
  const feed = [
    msg('agent', 'ta', 'First hint.'),
    msg('user', 'u1', 'ok'),
    msg('agent', 'sa', 'Peer remark.'),
    msg('agent', 'ta', '  Second hint.  '),
    msg('agent', 'ta', '   '),
    msg('user', 'ta', 'a person whose id happens to match'),
  ]

  it('returns the newest non-empty message of that agent, trimmed', () => {
    expect(latestAgentWord(feed, 'ta')).toBe('Second hint.')
  })

  it('ignores other agents and people', () => {
    expect(latestAgentWord(feed, 'sa')).toBe('Peer remark.')
    expect(latestAgentWord(feed, 'u1')).toBeNull()
  })

  it('has nothing to say without an agent or without its messages', () => {
    expect(latestAgentWord(feed, null)).toBeNull()
    expect(latestAgentWord(feed, undefined)).toBeNull()
    expect(latestAgentWord([], 'ta')).toBeNull()
  })
})
