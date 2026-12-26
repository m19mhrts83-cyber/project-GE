// Runs src/worker.ts's activate(orca) with the orca object Orca passes, over a mock host.
import { mkdtempSync, readFileSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { assert, mockHost, mountWorker, test } from 'orca/testing'
import { sampleDeck } from './sample'
import * as main from './worker'

function deckFile(content: string): string {
  const dir = mkdtempSync(join(tmpdir(), 'request-deck-'))
  const path = join(dir, 'deck.json')
  writeFileSync(path, content)
  return path
}

test('deck.json を読み、状態欄に松野さんの番を出す', async () => {
  process.env.REQUEST_DECK_PATH = deckFile(JSON.stringify({ ...sampleDeck, generated_at_ms: Date.now() }))
  const host = mockHost()
  const worker = await mountWorker(main, { host })
  const view = (await worker.request('deck.get')) as { deck: { keys: unknown[] }; stale: boolean; error: null }
  assert.equal(view.deck.keys.length, sampleDeck.keys.length)
  assert.equal(view.stale, false)
  assert.equal(view.error, null)
  const bars = host.callsOf('statusBar.update') as { text: string; tone: string }[]
  assert.ok(bars.length > 0)
  assert.equal(bars[bars.length - 1].text, '松野さんの番 3')
  assert.equal(bars[bars.length - 1].tone, 'warning')
  assert.deepEqual(worker.refusals, [])
  await worker.deactivate()
})

test('deck.open は deck.json の URL を開き、知らないキーと許していない URL は開かない', async () => {
  const evil = { ...sampleDeck.keys[0], key: 'deal:evil', url: 'https://example.com/x' }
  process.env.REQUEST_DECK_PATH = deckFile(
    JSON.stringify({ ...sampleDeck, generated_at_ms: Date.now(), keys: [...sampleDeck.keys, evil] })
  )
  const opened: string[] = []
  main.setOpenerForTest(async (url) => {
    opened.push(url)
  })
  const worker = await mountWorker(main, { host: mockHost() })
  assert.deepEqual(await worker.request('deck.open', { key: 'item:101' }), { opened: true })
  assert.deepEqual(opened, ['orca://bot/sample-bot-004?botItem=101'])
  await assert.rejects(worker.request('deck.open', { key: 'item:999' }))
  await assert.rejects(worker.request('deck.open', { key: 'deal:evil' }))
  assert.equal(opened.length, 1)
  main.setOpenerForTest(null)
  await worker.deactivate()
})

test('ファイルが無い・壊れている時は理由を返す', async () => {
  process.env.REQUEST_DECK_PATH = join(tmpdir(), 'request-deck-missing', 'deck.json')
  const worker = await mountWorker(main, { host: mockHost() })
  const missing = (await worker.request('deck.get')) as { deck: null; error: string }
  assert.equal(missing.deck, null)
  assert.match(missing.error, /まだありません/)
  await worker.deactivate()

  process.env.REQUEST_DECK_PATH = deckFile('{broken')
  const worker2 = await mountWorker(main, { host: mockHost() })
  const broken = (await worker2.request('deck.get')) as { error: string }
  assert.match(broken.error, /読めません/)
  await worker2.deactivate()
})

test('storage のダミーがあればファイルを読まずにそれを出し、押しても開かない', async () => {
  process.env.REQUEST_DECK_PATH = join(tmpdir(), 'request-deck-missing', 'deck.json')
  const opened: string[] = []
  main.setOpenerForTest(async (url) => {
    opened.push(url)
  })
  const worker = await mountWorker(main, { host: mockHost({ storage: { sampleDeck } }) })
  const view = (await worker.request('deck.get')) as { sample: boolean }
  assert.equal(view.sample, true)
  assert.deepEqual(await worker.request('deck.open', { key: 'item:101' }), { opened: false })
  assert.deepEqual(opened, [])
  main.setOpenerForTest(null)
  await worker.deactivate()
})

test('まとめ押しは画面を順に開いて記録し、状態キーも開ける。禁じた物は断る', async () => {
  const bad = { key: 'macro:bad', id: 'bad', label: '送信まとめ', steps: [{ open: 'https://jarvis-dashboard-amber.vercel.app/kpi' }] }
  process.env.REQUEST_DECK_PATH = deckFile(
    JSON.stringify({ ...sampleDeck, generated_at_ms: Date.now(), macros: [...(sampleDeck.macros ?? []), bad] })
  )
  const logPath = join(mkdtempSync(join(tmpdir(), 'request-deck-log-')), 'press_log.jsonl')
  process.env.REQUEST_DECK_PRESS_LOG = logPath
  const opened: string[] = []
  main.setOpenerForTest(async (url) => {
    opened.push(url)
  })
  main.setGapForTest(async () => {})
  const worker = await mountWorker(main, { host: mockHost() })
  assert.deepEqual(await worker.request('deck.macro', { id: 'morning_round' }), { opened: 2, tab: 'buy' })
  assert.deepEqual(opened, [
    'https://jarvis-dashboard-amber.vercel.app/kpi/red',
    'https://jarvis-dashboard-amber.vercel.app/schedule-watch'
  ])
  await assert.rejects(worker.request('deck.macro', { id: 'bad' }), /送信/)
  await assert.rejects(worker.request('deck.macro', { id: 'nope' }))
  assert.deepEqual(await worker.request('deck.open', { key: 'status:red_streak' }), { opened: true })
  await assert.rejects(worker.request('deck.open', { key: 'status:owner_turn' }))
  assert.equal(opened.length, 3)
  await new Promise((r) => setTimeout(r, 50))
  const log = readFileSync(logPath, 'utf8').trim().split('\n').map((l) => JSON.parse(l) as { key: string; at: number })
  assert.deepEqual(log.map((l) => l.key), ['macro:morning_round', 'status:red_streak'])
  main.setOpenerForTest(null)
  main.setGapForTest(null)
  delete process.env.REQUEST_DECK_PRESS_LOG
  await worker.deactivate()
})
