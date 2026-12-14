// The board's strings, held to the rules that only bite in production.
//
// vue-i18n reads a literal `@` as a linked-message marker and `|` as a plural
// separator, and in a production build an unparsable message throws where the dev
// and test builds only warn. So the bundles are checked directly: both locales carry
// the same keys, nothing the components or the controller can ask for is missing, and
// no message carries either character.

import { describe, expect, it } from 'vitest'
import { createI18n } from 'vue-i18n'
import en from '../locales/en.json'
import zhTW from '../locales/zh-TW.json'
import { ERROR_KEYS } from '../composables/useGameState'

type Tree = { [key: string]: string | Tree }
const enGame = (en as { activities: { game: Tree } }).activities.game
const zhGame = (zhTW as { activities: { game: Tree } }).activities.game

function flatten(tree: Tree, prefix = ''): Record<string, string> {
  const out: Record<string, string> = {}
  for (const [key, value] of Object.entries(tree)) {
    if (typeof value === 'string') out[`${prefix}${key}`] = value
    else Object.assign(out, flatten(value, `${prefix}${key}.`))
  }
  return out
}

const enFlat = flatten(enGame)
const zhFlat = flatten(zhGame)

const sources = import.meta.glob(['/src/**/*.vue', '/src/**/*.ts', '!/src/**/__tests__/**'], {
  query: '?raw',
  import: 'default',
  eager: true,
}) as Record<string, string>

const i18n = createI18n({
  legacy: false,
  locale: 'en',
  messages: { en: en as never, 'zh-TW': zhTW as never },
})

describe('game locales', () => {
  it('en and zh-TW declare identical key sets', () => {
    expect(Object.keys(enFlat).sort()).toEqual(Object.keys(zhFlat).sort())
  })

  it('translates every key to a non-empty string in both locales', () => {
    for (const [locale, flat] of [['en', enFlat], ['zh-TW', zhFlat]] as const) {
      for (const [key, value] of Object.entries(flat)) {
        expect(value, `${locale}.${key}`).not.toBe('')
      }
    }
  })

  it('carries no raw @ or | that vue-i18n would parse as syntax', () => {
    for (const [locale, flat] of [['en', enFlat], ['zh-TW', zhFlat]] as const) {
      for (const [key, value] of Object.entries(flat)) {
        expect(value, `${locale}.${key}`).not.toMatch(/[@|]/)
      }
    }
  })

  it('uses the same placeholders in both locales', () => {
    const slots = (text: string) => [...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort()
    for (const key of Object.keys(enFlat)) {
      expect(slots(zhFlat[key] ?? ''), key).toEqual(slots(enFlat[key]!))
    }
  })

  it('has every statically referenced key', () => {
    const referenced = new Set<string>()
    for (const source of Object.values(sources)) {
      for (const match of source.matchAll(/\$?t\(\s*['"`]activities\.game\.([A-Za-z0-9_.]+)['"`]/g)) {
        referenced.add(match[1]!)
      }
    }
    expect(referenced.size).toBeGreaterThan(10)
    expect([...referenced].filter((key) => !(key in enFlat) || !(key in zhFlat))).toEqual([])
  })

  it('has a message for every error the controller can raise, and the fallback', () => {
    const keys = new Set([...Object.values(ERROR_KEYS), 'generic'])
    for (const key of keys) {
      expect(`error.${key}` in enFlat, `en error.${key}`).toBe(true)
      expect(`error.${key}` in zhFlat, `zh-TW error.${key}`).toBe(true)
    }
  })

  it('has a banner for every way a round can end', () => {
    for (const reason of ['all_racks_empty', 'stalled', 'time_up', 'ended']) {
      expect(`finished.${reason}` in enFlat, `en ${reason}`).toBe(true)
      expect(`finished.${reason}` in zhFlat, `zh-TW ${reason}`).toBe(true)
    }
  })

  it('renders placeholders in both locales rather than showing them', () => {
    for (const locale of ['en', 'zh-TW'] as const) {
      const line = i18n.global.t('activities.game.seatCount', { name: 'Amy', count: 6 }, { locale })
      expect(line).toContain('Amy')
      expect(line).toContain('6')
      expect(line).not.toMatch(/[{}]/)
    }
  })
})
