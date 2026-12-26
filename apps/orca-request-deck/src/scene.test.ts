import { assert, test } from 'orca/testing'
import type { DeckMacro } from 'orca'
import { DEFAULT_SCENES, macroRefused, pickScene, sceneForHour } from './scene'

test('時刻で場面を選ぶ（夜は日をまたぐ）', () => {
  assert.equal(sceneForHour(DEFAULT_SCENES, 5).id, 'morning')
  assert.equal(sceneForHour(DEFAULT_SCENES, 9).id, 'morning')
  assert.equal(sceneForHour(DEFAULT_SCENES, 10).id, 'desk')
  assert.equal(sceneForHour(DEFAULT_SCENES, 17).id, 'desk')
  assert.equal(sceneForHour(DEFAULT_SCENES, 18).id, 'night')
  assert.equal(sceneForHour(DEFAULT_SCENES, 0).id, 'night')
  assert.equal(sceneForHour(DEFAULT_SCENES, 4).id, 'night')
  assert.equal(pickScene(DEFAULT_SCENES, 'desk', 23).id, 'desk')
  assert.equal(pickScene(DEFAULT_SCENES, 'nope', 7).id, 'morning')
})

test('承認・送信・削除・お金に関わる物は1押しにしない', () => {
  const ok: DeckMacro = { key: 'macro:a', id: 'a', label: '朝の見回り', steps: [{ open: 'https://jarvis-dashboard-amber.vercel.app/kpi' }, { tab: 'buy' }] }
  assert.equal(macroRefused(ok), null)
  assert.match(macroRefused({ ...ok, label: '承認まとめ' }) ?? '', /承認/)
  assert.match(macroRefused({ ...ok, note: '下書きを送信' }) ?? '', /送信/)
  assert.match(macroRefused({ ...ok, steps: [{ open: 'https://jarvis-dashboard-amber.vercel.app/x/削除' }] }) ?? '', /削除/)
  assert.match(macroRefused({ ...ok, label: '振込の確認' }) ?? '', /振込/)
  assert.equal(macroRefused({ ...ok, steps: [{ tab: 'money' }] }), 'お金のタブ')
  assert.equal(macroRefused({ ...ok, steps: [] }), '手順の数が合わない')
  assert.equal(macroRefused({ ...ok, steps: [{ run: 'x' } as never] }), '開く・タブ以外の手順')
})
