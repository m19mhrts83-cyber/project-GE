import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

// トップページ（チャット画面）の改善履歴の最新1件のお知らせ（2026-12-11 松野さん了承）
function load(entries, { closed = '', features = { change_log: { members: true } } } = {}) {
  const cls = () => { const s = new Set(['hidden']); return { add: c => s.add(c), remove: c => s.delete(c), toggle: (c, on) => (on ? s.add(c) : s.delete(c)), contains: c => s.has(c) }; };
  const els = { changeLogBanner: { classList: cls() }, changeLogBannerText: { textContent: '' }, changeLogBannerOpen: {}, changeLogBannerClose: {} };
  const store = new Map(closed ? [['qa_change_log_banner_closed', closed]] : []);
  const localStorage = { getItem: k => store.get(k) ?? null, setItem: (k, v) => store.set(k, v), removeItem: k => store.delete(k) };
  const document = { getElementById: id => els[id] || null, addEventListener() {}, createElement: () => ({}) };
  const app = vm.runInNewContext(readFileSync(new URL('../../../215_kamiooya/C1_cursor/1c_神・大家さん倶楽部_AI推進/神・大家さん倶楽部情報Q&Aチャットボット/app.js', import.meta.url), 'utf8') + '\nApp;', { document, window: {}, console, URL, localStorage, Date });
  app.state.features = features;
  const switched = [];
  app.apiClient = async (method, path) => { assert.equal(path, '/change-log'); return { entries }; };
  app.switchScreen = name => switched.push(name);
  return { app, els, store, switched };
}
const today = () => { const d = new Date(Date.now() + 9 * 3600000); return d.toISOString().slice(0, 10); };

test('最新1件を出し、押すと改善履歴タブへ・×で閉じると同じ行は出さない', async () => {
  const day = today();
  const { app, els, store, switched } = load([{ released_on: day, title: '講座を指定した要約' }, { released_on: '2026-11-20', title: '古い行' }]);
  await app.loadChangeLogBanner();
  assert.equal(els.changeLogBanner.classList.contains('hidden'), false);
  assert.match(els.changeLogBannerText.textContent, /講座を指定した要約$/);
  els.changeLogBannerOpen.onclick();
  assert.deepEqual(switched, ['changeLog']);
  els.changeLogBannerClose.onclick();
  assert.equal(els.changeLogBanner.classList.contains('hidden'), true);
  assert.equal(store.get('qa_change_log_banner_closed'), day + '|講座を指定した要約');
  const again = load([{ released_on: day, title: '講座を指定した要約' }], { closed: day + '|講座を指定した要約' });
  await again.app.loadChangeLogBanner();
  assert.equal(again.els.changeLogBanner.classList.contains('hidden'), true);
});

test('管理者向けの行には印。古い行・空・スイッチ無し・読めない時は出さない', async () => {
  const day = today();
  const a = load([{ released_on: day, title: '承認の作り直し', admin_only: true }]);
  await a.app.loadChangeLogBanner();
  assert.match(a.els.changeLogBannerText.textContent, /【管理者向け】承認の作り直し/);
  for (const [entries, opts] of [[[{ released_on: '2026-01-01', title: '古い' }], {}], [[], {}], [[{ released_on: day, title: 'x' }], { features: {} }]]) {
    const b = load(entries, opts);
    await b.app.loadChangeLogBanner();
    assert.equal(b.els.changeLogBanner.classList.contains('hidden'), true);
  }
  const c = load([]);
  c.app.apiClient = async () => { throw new Error('offline'); };
  await c.app.loadChangeLogBanner();
  assert.equal(c.els.changeLogBanner.classList.contains('hidden'), true);
});
