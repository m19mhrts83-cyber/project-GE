import { test } from 'node:test';
import assert from 'node:assert/strict';
import { BOARDS, BAN_MAX, NO_SOURCE, boardOf, cardBoard, turnItems, tabCounts, boardItems, boardBans, banFromCard, splitValue, conclusion, tileGroups, sigCounts, waitBuckets, redRows, drillFacts } from '../lib/kpiBoards.ts';

const card = (id, o = {}) => ({ id, name: id, value: '1件', target: '', state: 'ok', delta: null, spark: [], freshness: '', source: '', definition: '', num: 1, ...o });
const behind = (id, o = {}) => card(id, { state: 'behind', num: 5, goal: 0, better: 'down', value: '5件', ...o });

test('枚は 要対応＋4枚。キーは並び順・知らない id は要対応', () => {
  assert.deepEqual(BOARDS.map((b) => b.id), ['todo', 'judge', 'stuck', 'work', 'ai']);
  assert.deepEqual(BOARDS.map((b) => b.key), ['1', '2', '3', '4', '5']);
  assert.equal(boardOf('work').label, '仕事の流れ');
  assert.equal(boardOf('nope').id, 'todo');
  assert.equal(boardOf(undefined).id, 'todo');
});

test('大家業とお金・月1の点数は毎日の枚に入れない', () => {
  for (const id of ['landlord_cf', 'buy_funnel', 'portability', 'uiux', 'unknown_card']) assert.equal(cardBoard(id), 'monthly');
  assert.equal(cardBoard('project_abc'), 'work');
  assert.equal(turnItems([behind('landlord_cf')]).length, 0);
});

test('松野さんの番: 操作待ち・3日超の待ち・見直し待ち・読み替え確認', () => {
  const items = turnItems(
    [
      card('owner_wait', { state: 'behind', num: 4, goal: 1, better: 'down' }),
      card('zaim_link', { needsOwner: '操作待ち 2件' }),
      behind('decision_review_due', { num: 2 }),
      card('voice_pending', { num: 3, state: 'draft' }),
      behind('overdue_backlog'),
      card('schedule_health'),
    ],
    { wait: { n: 20, over3: 7, oldest: 14.9 } },
  );
  const mine = items.filter((i) => i.turn === 'owner');
  assert.deepEqual(mine.map((i) => i.id).sort(), ['decision_review_due', 'owner_wait', 'voice_pending', 'zaim_link']);
  assert.ok(mine.every((i) => i.who === '松野さん'));
  assert.match(mine.find((i) => i.id === 'owner_wait').detail, /7件/);
  assert.equal(mine.find((i) => i.id === 'owner_wait').title, '判断待ちが3日を越えた');
  assert.equal(mine.find((i) => i.id === 'owner_wait').value, '7件');
  assert.equal(mine.find((i) => i.id === 'owner_wait').due.over, true);
  const t = items.filter((i) => i.turn === 'tantou');
  assert.deepEqual(t.map((i) => i.id), ['overdue_backlog']);
  assert.equal(t[0].who, '大佐');
  // 並び: 松野さんの番が先
  assert.equal(items[items.length - 1].turn, 'tantou');
  assert.deepEqual(tabCounts(items), { todo: 4, judge: 3, stuck: 1, work: 0, ai: 0 });
  assert.equal(boardItems(items, 'work').length, 1);
  assert.equal(boardItems(items, 'todo').length, 5);
});

test('待ちが線の内側なら松野さんの番にしない（黄でも担当の行）', () => {
  const items = turnItems([card('owner_wait', { state: 'behind', num: 2, goal: 1, better: 'down' })], { wait: { n: 3, over3: 0, oldest: 2 } });
  assert.equal(items.length, 1);
  assert.equal(items[0].turn, 'tantou');
});

test('続いている赤: 松野さんの判断待ちの信号を1件ずつ・残りは担当（ラス隊長）の1行', () => {
  const v = (id, stage, o = {}) => ({ id, title: `信号${id}`, stage, is_open: true, days: 7, overLine: true, nextLook: '2026-12-24', ...o });
  const c = behind('red_streaks', { needsOwner: '松野さんの判断待ち 1件' });
  const items = turnItems([c], { red: { views: [v('a', 'owner'), v('b', 'rasu'), v('c', 'owner', { is_open: false })], ownerWait: 1, lineDays: 6 } });
  assert.deepEqual(items.map((i) => [i.id, i.turn, i.who]), [['red:a', 'owner', '松野さん'], ['red_streaks:tantou', 'tantou', 'ラス隊長']]);
  assert.equal(items[0].due.text, '次に見る 12/24');
  assert.equal(tabCounts(items).stuck, 1);
  // 信号の中身が読めない時はカードの1行で出す（番を落とさない）
  const fallback = turnItems([c], {});
  assert.deepEqual(fallback.map((i) => [i.id, i.turn]), [['red_streaks', 'owner']]);
});

test('大きな数字は1枚3つまで・元が無ければ「元なし」', () => {
  assert.equal(BAN_MAX, 3);
  for (const b of BOARDS) assert.ok(boardBans(b.id, [], [], {}).length <= 3, b.id);
  const bans = boardBans('stuck', [card('schedule_health', { value: '94.5%', unit: '%', goal: 95 })], []);
  assert.deepEqual(bans.map((b) => b.value), [NO_SOURCE, '94.5', NO_SOURCE]);
  assert.equal(bans[1].unit, '%');
  assert.equal(bans[0].sig, 'none');
  const un = banFromCard(card('x', { state: 'unconnected', value: '未接続', num: null, spark: [1, 2] }));
  assert.equal(un.value, NO_SOURCE);
  assert.deepEqual(un.spark, []);
  assert.equal(boardBans('todo', [], [], {})[1].value, NO_SOURCE);
  assert.equal(boardBans('todo', [], [], { wait: { n: 2, over3: 0, oldest: 1 } })[1].value, '0');
});

test('数字と単位を分ける', () => {
  assert.deepEqual(splitValue('94.5%'), { value: '94.5', unit: '%' });
  assert.deepEqual(splitValue('−34.0万円'), { value: '−34.0', unit: '万円' });
  assert.deepEqual(splitValue('1,234件'), { value: '1,234', unit: '件' });
  assert.deepEqual(splitValue('残 277件'), { value: '277', unit: '件' });
  assert.deepEqual(splitValue('収集が停止'), { value: '収集が停止', unit: '' });
});

test('結論の1行', () => {
  assert.match(conclusion('todo', [], []), /^今は松野さんの番はありません。/);
  const items = turnItems([card('zaim_link', { name: 'Zaim', needsOwner: '操作待ち' }), behind('overdue_backlog', { name: '期日切れ' })]);
  assert.match(conclusion('todo', items, []), /松野さんの番は 1件。一番急ぐのは「Zaim：松野さん待ち」。担当が持っている赤 0件・黄 1件。/);
  assert.match(conclusion('stuck', items, []), /松野さんの番が 1件（「Zaim：松野さん待ち」）/);
  assert.match(conclusion('work', items, []), /松野さんの番は無し。.*一番悪いのは「期日切れ」/);
  assert.match(conclusion('ai', items, [card('ai_usage'), card('agent_pace', { state: 'draft' })]), /赤も黄も無し。1件が目標どおり・1件は目標が未定か元なし。/);
});

test('松野さんの番の行: 題は起きている事・値は待ちの数・開く先の呼び名', () => {
  const items = turnItems(
    [card('zaim_link', { value: '79.4%', needsOwner: '操作待ち', href: '/kpi?zaim=open' }), card('backup_health', { name: 'バックアップの健全さ', needsOwner: 'Time Machine が未設定' }), card('voice_pending', { num: 3, state: 'draft', href: '/' })],
    { zaim: { needsDecision: 0, ownerActions: 2 } },
  );
  const z = items.find((i) => i.id === 'zaim_link');
  assert.equal(z.value, '2件');
  assert.equal(z.action, '直し方を開く');
  assert.match(z.detail, /要判断 0件・操作 2件（正常な口座 79.4%）/);
  const b = items.find((i) => i.id === 'backup_health');
  assert.equal(b.title, 'バックアップの健全さ：松野さん待ち');
  assert.equal(b.action, null); // 開く先が無い行にボタンの字を出さない
  assert.equal(items.find((i) => i.id === 'voice_pending').action, 'ホームで答える');
});

test('任せる候補は出た時だけ松野さんの番（判断の枚）', () => {
  assert.equal(turnItems([], { delegate: { kinds: [] } }).length, 0);
  const items = turnItems([], { delegate: { kinds: ['A', 'B'] } });
  assert.deepEqual(items.map((i) => [i.id, i.board, i.turn, i.value]), [['delegate', 'judge', 'owner', '2種類']]);
  assert.equal(tabCounts(items).judge, 1);
});

test('全部の数字の札: 枚ごと・月1は別・元なし', () => {
  const g = tileGroups([card('owner_wait', { name: '判断待ちの日数' }), card('landlord_cf', { name: '大家業：月 CF' }), card('stall', { name: '停滞：日数', state: 'preparing', value: '準備中' })]);
  assert.deepEqual(g.map((x) => [x.id, x.tiles.length]), [['judge', 1], ['stuck', 1], ['monthly', 1]]);
  assert.equal(g[1].tiles[0].value, NO_SOURCE);
  assert.equal(g[1].tiles[0].name, '停滞');
  assert.equal(g[2].label, '月1で見る物');
  assert.equal(tileGroups([card('project_x', { name: 'プロジェクト：引っ越し' })])[0].tiles[0].name, '引っ越し');
  assert.deepEqual(sigCounts([card('a'), behind('b'), card('c', { state: 'unconnected' })]), { red: 0, yellow: 1, green: 1, none: 1 });
});

test('待ちの古さの箱: 線（3日）の外を分ける', () => {
  const b = waitBuckets([0.2, 1, 1.5, 3, 3.1, 7, 20.7, NaN]);
  assert.deepEqual(b.map((x) => x.n), [2, 2, 2, 1]);
  assert.deepEqual(b.map((x) => x.over), [false, false, true, true]);
  assert.deepEqual(waitBuckets([]).map((x) => x.n), [0, 0, 0, 0]);
});

test('続いている赤の行: 開いている物だけ・長い順・残りの数', () => {
  const v = (id, days, o = {}) => ({ id, title: id, days, is_open: true, overLine: days >= 6, stage: 'rasu', ...o });
  const r = redRows([v('a', 3), v('b', 20, { stage: 'owner' }), v('c', 9, { is_open: false }), v('d', 10)], 6, { rasu: 'ラス隊長が対応中', owner: '松野さんの判断待ち' }, 2);
  assert.deepEqual(r.rows.map((x) => [x.id, x.pct, x.over, x.mine]), [['b', 100, true, true], ['d', 50, true, false]]);
  assert.equal(r.rows[0].linePct, 30);
  assert.equal(r.rows[1].stage, 'ラス隊長が対応中');
  assert.equal(r.rest, 1);
  assert.deepEqual(redRows([], 6, {}), { rows: [], rest: 0 });
});

test('掘り下げ: 札は掘り下げの画面へ・決め方と元は空を出さない', () => {
  assert.equal(tileGroups([card('owner_wait', { href: '/mail' })])[0].tiles[0].href, '/kpi/metric/owner_wait');
  const f = drillFacts({ target: '0件', draft: true, freshness: '最新 12/23', stale: true, source: '', definition: '数え方' });
  assert.deepEqual(f.map((x) => x.label), ['目標', '鮮度', '定義']);
  assert.match(f[0].text, /定義案/);
  assert.match(f[1].text, /古い/);
});
