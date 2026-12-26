// `orca plugin test .` runs this in Node with the same runtime and checks Orca uses.
import { assert, mockHost, mount, test } from 'orca/testing'
import type { DeckView } from 'orca'
import * as panel from './panel'
import { sampleDeck } from './sample'

const sampleView: DeckView = { deck: sampleDeck, error: null, stale: false, sample: false }

test('松野さんの番の数・区分のタブ・キーを出し、押せばそのキーを開く', async () => {
  const opened: string[] = []
  const host = mockHost({
    requests: {
      'deck.get': () => sampleView,
      'deck.open': ({ key }) => {
        opened.push(key)
        return { opened: true }
      }
    }
  })
  const view = await mount(panel, { host })
  assert.ok(view.find({ text: '松野さんの番 3件' }))
  assert.ok(view.find({ text: 'サンプル物件A' }))
  assert.ok(view.find({ text: '返事あり' }))
  // 相手待ち・予定は畳んである
  assert.equal(view.find({ text: 'サンプル物件C' }), null)

  await view.press({ text: 'サンプル物件A' })
  assert.deepEqual(opened, ['deal:sample-a'])

  await view.select({ type: 'Tabs' }, 'money')
  assert.ok(view.find({ text: '融資の資料をそろえる' }))
  await view.press({ text: '融資の資料をそろえる' })
  assert.deepEqual(opened, ['deal:sample-a', 'item:104'])

  // 書き出しが変わった知らせ
  await view.post('deck.changed', {
    ...sampleView,
    deck: { ...sampleDeck, counts: { ...sampleDeck.counts, owner_turn: 7 } }
  })
  assert.ok(view.find({ text: '松野さんの番 7件' }))
  assert.deepEqual(view.errors, [])
  assert.deepEqual(view.refusals, [])
  await view.unmount()
})

test('deck.json が無い時は理由を出す', async () => {
  const host = mockHost({
    requests: { 'deck.get': () => ({ deck: null, error: 'deck.json がまだありません', stale: true, sample: false }) }
  })
  const view = await mount(panel, { host })
  assert.ok(view.find({ text: 'deck.json がまだありません' }))
  assert.ok(view.find({ text: '松野さんの番 -件' }))
  await view.unmount()
})

test('物件が読めなかった時は前回の件数を添えて知らせる', async () => {
  const deck = { ...sampleDeck, sources: { ...sampleDeck.sources, deals: { ok: false, error: 'RuntimeError', stale_kept: 4 } } }
  const host = mockHost({ requests: { 'deck.get': () => ({ ...sampleView, deck }) } })
  const view = await mount(panel, { host })
  assert.ok(view.find({ text: /物件を読めず、前回の 4 件/ }))
  await view.unmount()
})

test('場面（夜）: 状態キーを色と数で出し、松野さんの番を先頭に、まとめ押しでタブも替える', async () => {
  const macros: string[] = []
  const host = mockHost({
    requests: {
      'deck.get': () => sampleView,
      'deck.macro': ({ id }) => {
        macros.push(id)
        return { opened: 1, tab: 'team' }
      }
    }
  })
  const view = await mount(panel, { host, persisted: { plugin: { scene: 'night', tab: 'buy' } } })
  // 状態キー: 1以上は赤、0は緑
  assert.ok(view.find({ text: '止まった定時' }))
  assert.ok(view.find({ text: '2本' }))
  assert.ok(view.find({ text: '0件' }))
  assert.ok(view.find({ text: '松野さんの番 3（全区分）' }))
  // 夜は AIチームのタブが既定
  assert.ok(view.find({ text: '週1レビューの段取り' }) === null)
  await view.press({ text: '夜の締め' })
  assert.deepEqual(macros, ['night_round'])
  assert.ok(view.find({ text: /夜の締め: 1画面を開きました/ }))
  assert.deepEqual(view.errors, [])
  await view.unmount()
})

test('場面を選び直すと既定のタブが替わる', async () => {
  const host = mockHost({ requests: { 'deck.get': () => sampleView } })
  const view = await mount(panel, { host, persisted: { plugin: { scene: 'night' } } })
  assert.ok(view.find({ text: '依頼デッキを作る' }))
  await view.select({ label: '場面' }, 'morning')
  assert.ok(view.find({ text: 'サンプル物件B' }))
  assert.deepEqual(view.errors, [])
  await view.unmount()
})
