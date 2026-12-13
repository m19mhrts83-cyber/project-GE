// Runs src/worker.ts's activate(orca) with the orca object Orca passes, over a mock host.
import { mkdtempSync, writeFileSync } from 'node:fs'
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
