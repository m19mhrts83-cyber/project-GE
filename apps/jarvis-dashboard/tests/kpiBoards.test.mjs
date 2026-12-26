import { test } from 'node:test';
import assert from 'node:assert/strict';
import { BOARDS, BAN_MAX, NO_SOURCE, boardOf, cardBoard, turnItems, tabCounts, boardItems, boardBans, banFromCard, splitValue, conclusion, tileGroups, sigCounts, waitBuckets, redRows, drillFacts, scopeCheck, rowCardId, RED_LIST_HREF, nextStep, freshNotes, freshFlag, freshText, isMine } from '../lib/kpiBoards.ts';

const card = (id, o = {}) => ({ id, name: id, value: '1件', target: '', state: 'ok', delta: null, spark: [], freshness: '', source: '', definition: '', num: 1, ...o });
const behind = (id, o = {}) => card(id, { state: 'behind', num: 5, goal: 0, better: 'down', value: '5件', ...o });

test('枚は 要対応＋4枚＋大家業とお金（7）＋質問（8）＋トークン（9）＋株（0）。6 はキー盤。知らない id は要対応', () => {
  assert.deepEqual(BOARDS.map((b) => b.id), ['todo', 'judge', 'stuck', 'work', 'ai', 'estate', 'ask', 'tokens', 'value']);
  assert.deepEqual(BOARDS.map((b) => b.key), ['1', '2', '3', '4', '5', '7', '8', '9', '0']);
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
  assert.deepEqual(tabCounts(items), { todo: 4, judge: 3, stuck: 1, work: 0, ai: 0, estate: 0, ask: 0, tokens: 0, value: 0 });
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
    [card('zaim_link', { value: '79.4%', needsOwner: '操作待ち', href: '/kpi?zaim=open' }), card('backup_health', { name: 'バックアップの健全さ', needsOwner: 'Time Machine が未設定' }), card('voice_pending', { num: 3, state: 'draft', href: '/voice-corrections' })],
    { zaim: { needsDecision: 0, ownerActions: 2 } },
  );
  const z = items.find((i) => i.id === 'zaim_link');
  assert.equal(z.value, '2件');
  assert.equal(z.action, 'Zaimの直し方を見る');
  assert.match(z.detail, /要判断 0件・操作 2件（正常な口座 79.4%）/);
  const b = items.find((i) => i.id === 'backup_health');
  assert.equal(b.title, 'バックアップの健全さ：松野さん待ち');
  assert.equal(b.action, null); // 開く先が無い行にボタンの字を出さない
  assert.equal(items.find((i) => i.id === 'voice_pending').action, 'まとめて答える');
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

// 赤の数字（悪い向きが続いている）
const redc = (id, o = {}) => behind(id, { spark: [1, 3, 5], ...o });

test('集計範囲の照合: 対象が同じなら内訳が合う', () => {
  const cards = [redc('decision_review_due', { num: 2 }), card('schedule_health')];
  const items = turnItems(cards);
  const c = scopeCheck(cards, items);
  assert.equal(c.same, true);
  assert.deepEqual([c.mine, c.allRed, c.red.mine, c.rows.red], [1, 1, 1, 1]);
  assert.match(c.lines[0], /対象は同じ/);
  assert.equal(c.lines.length, 1);
  const none = scopeCheck([card('schedule_health')], turnItems([card('schedule_health')]));
  assert.equal(none.same, true);
  assert.match(none.lines[0], /対応なし/);
});

test('集計範囲の照合: 違う時は差の理由が読める（担当・月1・黄・数字でない物・済み・あとで）', () => {
  const cards = [
    redc('decision_review_due', { num: 2 }), // 赤 → 自分の対応
    redc('overdue_backlog'), // 赤 → 担当
    redc('landlord_cf'), // 赤 → 月1（ボードに出ない）
    redc('stall'), // 赤 → あとでにした想定（一覧から外す）
    card('voice_pending', { num: 3, state: 'draft' }), // 赤でない数字 → 自分の対応
  ];
  const all = turnItems(cards, { delegate: { kinds: ['A'] } });
  const items = all.filter((i) => i.id !== 'stall');
  const c = scopeCheck(cards, items);
  assert.equal(c.same, false);
  assert.equal(c.allRed, 4);
  assert.deepEqual(c.red, { mine: 1, done: 0, tantou: 1, later: 1, monthly: 1 });
  assert.equal(c.mine, 3);
  assert.equal(c.rows.red + c.rows.yellow + c.rows.other + c.rows.notCard, c.mine);
  assert.equal(c.rows.notCard, 1);
  assert.equal(c.red.mine + c.red.done + c.red.tantou + c.red.later + c.red.monthly, c.allRed);
  const text = c.lines.join(' ');
  for (const w of ['数える物が違います', '担当が持っている 1個', '月1で見る物 1個', 'あとでにした 1個', '数字でない物（任せる候補）1件']) assert.ok(text.includes(w), w);
  // 済みにした行は自分の対応から外れ、赤の行き先は「済みにした」
  const done = items.map((i) => (i.id === 'decision_review_due' ? { ...i, mark: { kind: 'done', text: 'x' } } : i));
  const d = scopeCheck(cards, done);
  assert.deepEqual([d.mine, d.red.mine, d.red.done], [2, 0, 1]);
});

test('集計範囲の照合: 1つの数字から複数の行（続いている赤）は数字1個・行は複数', () => {
  const cards = [redc('red_streaks', { num: 3 })];
  const view = (id) => ({ id, title: id, is_open: true, stage: 'owner', days: 5, overLine: true, nextLook: null });
  const items = turnItems(cards, { red: { views: [view('a'), view('b')], ownerWait: 2, lineDays: 3 } });
  const c = scopeCheck(cards, items);
  assert.deepEqual([c.allRed, c.red.mine, c.rows.red, c.rows.extra, c.same], [1, 1, 2, 1, false]);
  assert.match(c.lines.join(' '), /1つの数字から2件目より後の行/);
  assert.equal(rowCardId('red:a'), 'red_streaks');
  assert.equal(rowCardId('stall:tantou'), 'stall');
  assert.equal(rowCardId('delegate'), null);
});

test('要対応の頭: 自分の対応と全部の数字の赤を分けて出す・赤から一覧へ・0件は対応なし', () => {
  const cards = [redc('overdue_backlog'), redc('landlord_cf')];
  const bans = boardBans('todo', cards, turnItems(cards));
  assert.deepEqual(bans.map((b) => b.value + b.unit), ['0件', '2個', '1件']);
  assert.match(bans[0].label, /自分の対応/);
  assert.equal(bans[0].note, '対応なし');
  assert.equal(bans[1].label, '全部の数字の赤');
  assert.equal(bans[1].href, RED_LIST_HREF);
  assert.equal(RED_LIST_HREF, '/kpi/all?sig=red');
  assert.equal(boardBans('todo', [], [])[2].note, '対応なし');
});

test('次の一手: 一番急ぐ1件を抜き、下の列に重ねて出さない・無ければ null', () => {
  const cards = [redc('decision_review_due', { num: 2 }), card('voice_pending', { num: 3, state: 'draft' }), redc('overdue_backlog')];
  const items = turnItems(cards);
  const s = nextStep(items);
  assert.equal(s.next.id, items.filter(isMine)[0].id);
  assert.ok(!s.rest.some((i) => i.id === s.next.id));
  assert.equal(s.rest.length + 1, items.filter((i) => i.turn === 'owner').length);
  assert.ok(s.rest.every((i) => i.turn === 'owner')); // 担当の行は入れない
  assert.equal(s.left, 1);
  // 済みにした行は次の一手にしない（薄く下の列に残る）
  const done = items.map((i) => (i.id === s.next.id ? { ...i, mark: { kind: 'done', text: 'x' } } : i));
  const d = nextStep(done);
  assert.notEqual(d.next.id, s.next.id);
  assert.ok(d.rest.some((i) => i.id === s.next.id));
  assert.equal(d.left, 0);
  assert.deepEqual(nextStep(turnItems([redc('overdue_backlog')])), { next: null, rest: [], left: 0 });
});

test('取れた時刻・古い・未取得の札', () => {
  assert.equal(freshFlag({ state: 'ok', stale: true }), 'stale');
  assert.equal(freshFlag({ state: 'unconnected', stale: true }), 'missing');
  assert.equal(freshFlag({ state: 'preparing' }), 'missing');
  assert.equal(freshFlag({ state: 'behind' }), null);
  assert.equal(freshText({ freshness: '集計 3時間前' }), '集計 3時間前');
  assert.equal(freshText({ freshness: '—' }), null);
  assert.equal(freshText({ freshness: '' }), null);
  const cards = [card('stall', { stale: true, freshness: '集計 3日前' }), card('landlord_cf', { state: 'unconnected', num: null }), card('flow', { freshness: '集計 1時間前' })];
  const n = freshNotes(cards);
  assert.deepEqual(n.stale.map((x) => [x.id, x.fresh, x.href]), [['stall', '集計 3日前', '/kpi/metric/stall']]);
  assert.deepEqual(n.missing.map((x) => x.id), ['landlord_cf']); // 月1の物も入れる
  const tiles = tileGroups(cards).flatMap((g) => g.tiles);
  assert.deepEqual(tiles.map((t) => [t.id, t.flag, t.fresh]).sort(), [['flow', null, '集計 1時間前'], ['landlord_cf', 'missing', null], ['stall', 'stale', '集計 3日前']]);
  assert.deepEqual(freshNotes([card('flow')]), { stale: [], missing: [] });
});

/* ---------- 4者協議の締めの分 C3: 線の定義を画面に出す・今の判定とそろえる ---------- */

{
  const { lineDefs, turnItems: rows, scopeCheck: scope, nextStep: step, RED_SIGNALS_HREF } = await import('../lib/kpiBoards.ts');
  const { DELEGATE_MIN_N, DELEGATE_MIN_RATE, WAIT_LIMIT_DAYS, delegationCandidates } = await import('../lib/kpiDecisionVolume.ts');
  const c = (id, o = {}) => ({ id, name: id, value: '1', num: 1, spark: [], state: 'ok', source: 's', definition: 'd', ...o });

  test('C3 待ちの線（12/19 の決定）: 3日を越えた判断待ちの行は黄。元の数字が赤でも赤にしない', () => {
    // 元の数字は赤（達成が半分に届かない）。行は黄
    const wait = c('owner_wait', { state: 'behind', num: 6, goal: 1, better: 'down', href: '/mail' });
    const items = rows([wait], { wait: { n: 9, over3: 4, oldest: 8 } });
    assert.deepEqual(items.map((i) => [i.id, i.turn, i.sig]), [['owner_wait', 'owner', 'yellow']]);
    // 数の照合は足して元の数になる（赤の数字 1個は自分の対応へ・行は赤の数字から 1件）
    const sc = scope([wait], items);
    assert.deepEqual([sc.allRed, sc.red.mine, sc.rows.red, sc.mine], [1, 1, 1, 1]);
  });

  test('C3 ほかの松野さんの番（操作待ち・続いている赤の判断待ち）は赤のまま。次の一手は赤が先', () => {
    const items = rows(
      [c('owner_wait', { state: 'behind', num: 6, goal: 1, better: 'down' }), c('backup_health', { needsOwner: '未設定' }), c('red_streaks', { state: 'behind', num: 2, goal: 0, better: 'down' })],
      { wait: { n: 9, over3: 4, oldest: 8 }, red: { ownerWait: 1, lineDays: 6, views: [{ id: 'x1', title: '信号', is_open: true, stage: 'owner', days: 7, nextLook: null, overLine: true }] } },
    );
    const mine = items.filter((i) => i.turn === 'owner');
    assert.deepEqual(mine.map((i) => [i.id, i.sig]), [['backup_health', 'red'], ['red:x1', 'red'], ['owner_wait', 'yellow']]);
    assert.equal(step(items).next.id, 'backup_health');
  });

  test('C3 線の決め方を1行ずつ: 待ちの線・待ち日数の起点・任せる線・赤の一覧・数字の色', () => {
    const defs = lineDefs({ delegateMinN: DELEGATE_MIN_N, delegateMinRate: DELEGATE_MIN_RATE, redLineDays: 6 });
    assert.deepEqual(defs.map((d) => d.id), ['wait', 'wait_from', 'delegate', 'red_list', 'color']);
    const by = Object.fromEntries(defs.map((d) => [d.id, d]));
    assert.match(by.wait.text, new RegExp(`${WAIT_LIMIT_DAYS}日を越えたら黄。赤にするのは締切が近い物だけ`));
    assert.match(by.wait_from.text, /最後に動いた時刻から.*受け取った時刻から/);
    assert.match(by.delegate.text, /分母＝.*対象＝/);
    assert.equal(by.red_list.href, RED_SIGNALS_HREF);
    assert.match(by.red_list.text, /赤が出てから 6日目/);
    // 1行は1文の説明に収める（改行なし）
    for (const d of defs) assert.equal(/\n/.test(d.text), false);
  });

  test('C3 仮の線にだけ「仮」: 任せる線・数字の色。決まっている線（待ち・起点・赤の一覧）には付けない', () => {
    const defs = lineDefs({ delegateMinN: 10, delegateMinRate: 90, redLineDays: 6 });
    assert.deepEqual(defs.filter((d) => d.draft).map((d) => d.id), ['delegate', 'color']);
  });

  test('C3 画面の数は、判定に使っている数そのもの（任せる線）', () => {
    const text = lineDefs({ delegateMinN: DELEGATE_MIN_N, delegateMinRate: DELEGATE_MIN_RATE, redLineDays: null }).find((d) => d.id === 'delegate').text;
    assert.ok(text.includes(`${DELEGATE_MIN_RATE}% 以上`) && text.includes(`${DELEGATE_MIN_N}件以上`));
    // 線ちょうどは候補・線の下と件数不足は候補にしない
    const groups = [{ key: 'A', n: DELEGATE_MIN_N, hit: Math.ceil((DELEGATE_MIN_N * DELEGATE_MIN_RATE) / 100) }, { key: 'B', n: DELEGATE_MIN_N, hit: Math.ceil((DELEGATE_MIN_N * DELEGATE_MIN_RATE) / 100) - 1 }, { key: 'C', n: DELEGATE_MIN_N - 1, hit: DELEGATE_MIN_N - 1 }, { key: 'その他', n: 50, hit: 50 }];
    assert.deepEqual(delegationCandidates(groups, 5).map((g) => g.key), ['A']);
  });

  test('C3 続いている赤の設定を読めない時は、日数を書かない（当て推量の数を出さない）', () => {
    const t = lineDefs({ delegateMinN: 10, delegateMinRate: 90, redLineDays: null }).find((d) => d.id === 'red_list').text;
    assert.equal(/日目/.test(t), false);
  });
}
