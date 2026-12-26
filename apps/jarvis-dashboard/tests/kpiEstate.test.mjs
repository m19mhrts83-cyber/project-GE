import { test } from 'node:test';
import assert from 'node:assert/strict';
import { ESTATE_MAX, ESTATE_MISSING, YIELD_FIELDS, cfTile, estateConclusion, estateTiles, yieldPct, yieldSummary } from '../lib/kpiEstate.ts';
import { BOARDS, NO_SOURCE, boardBans, boardItems, cardBoard, phoneDigest, tabCounts, turnItems } from '../lib/kpiBoards.ts';

// 値は全部架空（実際の物件・金額ではない）
const NOW = Date.parse('2030-02-06T09:05:00+09:00');
const HREF = { pipeline: 'https://example.test/realestate/deals', intake: '/properties', finance: '/metrics' };
const f = (deal_id, field_id, value_number, o = {}) => ({ deal_id, field_id, value_number, value_text: null, updated_at: '2030-02-01T00:00:00Z', ...o });
const cfCard = (o = {}) => ({
  id: 'landlord_cf', name: '大家業：月 CF', value: '123,456円', valueLabel: '2030-01 の賃貸だけの手残り（法人＋個人・返済後）', target: '', state: 'behind', delta: null, spark: [1, 2], sparkDates: ['2029-12', '2030-01'],
  freshness: '財務の写し 2030-02-05 07:10', source: '', definition: '', num: 123456, prev: 100000, unit: '円', better: 'up', goal: 999999, ...o,
});
const input = (o = {}) => ({
  stages: { counts: { candidate: 12, inquiry: 3, replied: 1, researching: 4, viewing: 0, offer: 2, loan: 0, closing: 1 }, lastMoved: '2030-02-05T03:00:00Z' },
  week: { all: 9, kept: 5, weekStart: '2030-02-04' },
  yields: { checked: 4, over: 1, latest: '2030-02-03T01:00:00Z' },
  cf: cfCard(),
  now: NOW,
  href: HREF,
  ...o,
});

test('札は6つまで・グラフ無し・どの札にも「いつの値か」と飛び先がある', () => {
  const t = estateTiles(input());
  assert.equal(t.length, 6);
  assert.ok(t.length <= ESTATE_MAX);
  assert.deepEqual(t.map((x) => x.label), ['候補の物件', '問い合わせ〜内見の物件', '買付〜決済の物件', '今週入った物件', '15%を越えた物件', '大家業の月 CF（法人＋個人）']);
  assert.ok(t.every((x) => x.spark.length === 0), '推移の線は出さない');
  assert.ok(t.every((x) => x.asOf && x.href));
  assert.deepEqual(t.map((x) => x.value), ['12', '8', '3', '9', '1', '123,456']);
  assert.deepEqual(t.map((x) => x.href), [HREF.pipeline, HREF.pipeline, HREF.pipeline, HREF.intake, HREF.pipeline, HREF.finance]);
});

test('段階の札: 組ごとに足す・内訳を1行・読んだ時刻と最後に動いた日', () => {
  const t = estateTiles(input());
  assert.equal(t[1].note, '問い合わせ中 3・返事あり 1・調べ中 4・内見 0');
  assert.equal(t[2].note, '買付 2・融資 0・決済 1');
  assert.match(t[0].asOf, /2\/6 09:05 に読んだ値・段階が最後に動いた日 2\/5/);
  assert.equal(t[0].sig, 'none');
  assert.match(t[3].asOf, /今週（2\/4 月曜から）/);
  assert.equal(t[3].note, 'うち見送らず残っている 5件');
});

test('読めない数字は 0 にしない: 元なし（未取得）の札', () => {
  const t = estateTiles(input({ stages: null, week: null, yields: null, cf: undefined }));
  assert.equal(t.length, 6);
  assert.ok(t.every((x) => x.value === NO_SOURCE && x.asOf === ESTATE_MISSING && x.sig === 'none'));
});

test('15%の検算: 記録が1件も無い時は 0件と出さず未取得', () => {
  const t = estateTiles(input({ yields: { checked: 0, over: 0, latest: null } }))[4];
  assert.equal(t.value, NO_SOURCE);
  assert.equal(t.asOf, ESTATE_MISSING);
  const ok = estateTiles(input())[4];
  assert.equal(ok.note, '修繕後利回りを検算できた 4件のうち');
  assert.match(ok.asOf, /検算の記録の最新 2\/3/);
});

test('修繕後利回り: 年家賃÷（指値＋修繕＋諸費用）。足りない項目があれば計算しない', () => {
  const base = [f('a', 'rent_basis_man', 5), f('a', 'offer_plan_man', 300), f('a', 'repair_cost_real_man', 50)];
  assert.equal(yieldPct(base), null, '諸費用が空なら 0 として扱わない');
  assert.equal(yieldPct([...base, f('a', 'closing_costs_man', 50)]), 15);
  // 内訳が1つでもあれば内訳の合計を使う（手で入れた合計より先）
  assert.equal(yieldPct([...base, f('a', 'closing_costs_man', 50), f('a', 'closing_cost_brokerage_man', 100), f('a', 'closing_cost_registration_man', 50)]), 12);
  assert.equal(yieldPct([f('a', 'rent_basis_man', null, { value_text: '5' }), f('a', 'offer_plan_man', '1,000'), f('a', 'repair_cost_real_man', 0), f('a', 'closing_costs_man', 0)]), 6);
  assert.ok(YIELD_FIELDS.includes('closing_cost_disposal_man'));
});

test('検算のまとめ: 物件ごと・見送った物件は数えない・最新の記録の時刻', () => {
  const deal = (id, rent, at) => [f(id, 'rent_basis_man', rent, { updated_at: at }), f(id, 'offer_plan_man', 300), f(id, 'repair_cost_real_man', 50), f(id, 'closing_costs_man', 50)];
  const rows = [...deal('a', 5, '2030-02-03T00:00:00Z'), ...deal('b', 4, '2030-01-20T00:00:00Z'), ...deal('c', 9, '2030-02-04T00:00:00Z'), f('d', 'rent_basis_man', 9)];
  assert.deepEqual(yieldSummary(rows), { checked: 3, over: 2, latest: '2030-02-04T00:00:00Z' });
  assert.deepEqual(yieldSummary(rows, new Set(['c'])), { checked: 2, over: 1, latest: '2030-02-03T00:00:00Z' });
  assert.deepEqual(yieldSummary([]), { checked: 0, over: 0, latest: null });
});

test('月 CF の札: 月と財務の写しの時刻を出す・元のカードの色・未接続は未取得', () => {
  const t = cfTile(cfCard(), '/metrics');
  assert.equal(t.value, '123,456');
  assert.equal(t.unit, '円');
  assert.equal(t.asOf, '2030-01 の月（済んだ月の最新）・財務の写し 2030-02-05 07:10');
  assert.notEqual(t.sig, 'green');
  assert.match(cfTile(cfCard({ valueLabel: '2030-01 の賃貸だけの手残り（法人＋個人・返済後）（一部の記録だけ）' }), '/metrics').note, /一部の記録だけ/);
  for (const c of [undefined, cfCard({ state: 'unconnected', num: null, value: '未接続' })]) {
    const m = cfTile(c, '/metrics');
    assert.equal(m.value, NO_SOURCE);
    assert.equal(m.asOf, ESTATE_MISSING);
  }
});

test('結論の1行: 数えた数だけ。読めない時はそう書く', () => {
  assert.equal(estateConclusion(input()), '進めている物件は 23件（候補 12・問い合わせ〜内見 8・買付〜決済 3）。今週入ったのは 9件。');
  assert.equal(estateConclusion({ stages: null, week: null }), '物件の段階は読めませんでした。');
});

test('この枚は松野さんの番を増やさない（赤・黄の行は無い・数え方は前のまま）', () => {
  assert.equal(BOARDS.find((b) => b.id === 'estate').key, '7');
  assert.equal(cardBoard('landlord_cf'), 'monthly');
  const items = turnItems([cfCard({ needsOwner: undefined }), { ...cfCard(), id: 'buy_funnel' }]);
  assert.equal(items.length, 0);
  assert.equal(tabCounts(items).estate, 0);
  assert.equal(boardItems(items, 'estate').length, 0);
  assert.deepEqual(boardBans('estate', [], []), []);
  assert.deepEqual(phoneDigest('estate', [], []), { counts: [], links: [] });
});
