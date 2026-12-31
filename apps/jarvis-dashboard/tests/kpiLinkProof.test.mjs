import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { PROOF_CHECKS, agentStatus, checkText, proofView } from '../lib/kpiLinkProof.ts';

const data = JSON.parse(readFileSync(new URL('../data/askLinkProof.json', import.meta.url), 'utf8'));
const KEYS = PROOF_CHECKS.map(([k]) => k);
const all = (state, o = {}) => Object.fromEntries(KEYS.map((k) => [k, { state, note: 'x', ...o }]));
const agent = (id, checks, o = {}) => ({ id, name: id, group: 'x', connection: 'own', route: 'x', basis: 'x', due: '2030-01-10', checks, next: [], ...o });
const make = (agents, closed = null) => ({ ...data, agents, closed });
const NOW = Date.parse('2030-01-10T12:00:00+09:00');

test('未検証・口の完成待ち・未達は達成に数えない', () => {
  const v = proofView(make([agent('a', all('pass')), agent('b', { ...all('pass'), 2: { state: 'waiting', note: 'x' } }), agent('c', { ...all('pass'), 1: { state: 'fail', note: 'x' } }, { connection: 'none' })]), NOW);
  assert.deepEqual([v.achieved, v.total, v.counts.untested, v.counts.unlinked, v.checksPassed, v.checksTotal], [1, 3, 1, 1, 13, 15]);
  assert.equal(checkText(undefined).text, '未検証');
  assert.match(checkText({ state: 'waiting', note: 'x' }).text, /口の完成待ち/);
});

test('例外は松野さんの了承の記録がある時だけ達成になる', () => {
  const ex = (ok_ref) => agent('a', { ...all('pass'), 1: { state: 'exception', note: 'x', ok_ref } });
  assert.equal(agentStatus(ex(undefined)), 'untested');
  assert.equal(checkText(ex(undefined).checks[1]).text, '例外の了承待ち');
  assert.equal(agentStatus(ex('判断 1番')), 'exception');
  assert.equal(checkText({ state: 'exception', note: 'x', ok_ref: '判断 1番', ok_at: '2029-12-31' }).text, '例外（本人了承 12/31）');
});

test('①だけが了承つきの例外なら、項目は済みに数えるが担当は未検証のまま', () => {
  const v = proofView(make([agent('a', { ...all('untested'), 1: { state: 'exception', note: 'x', ok_ref: '判断 1番' } }, { connection: 'shared' })]), NOW);
  assert.deepEqual([v.achieved, v.counts.untested, v.counts.unlinked, v.checksPassed, v.checksException], [0, 1, 0, 1, 1]);
  const no = proofView(make([agent('a', { ...all('untested'), 1: { state: 'exception', note: 'x' } })]), NOW);
  assert.deepEqual([no.checksPassed, no.checksException], [0, 0]);
});

test('表示が終わるのは、全部達成して松野さんが確かめた時だけ', () => {
  const closed = { at: '2030-01-10', ref: '判断 2番' };
  const done = [agent('a', all('pass'))];
  assert.equal(proofView(make(done), NOW).ready, true);
  assert.equal(proofView(make(done, closed), NOW), null);
  assert.notEqual(proofView(make([agent('a', all('untested'))], closed), NOW), null);
  assert.notEqual(proofView(make([], closed), NOW), null);
});

test('期限は当日中は過ぎていない。達成した担当は過ぎた扱いにしない', () => {
  const over = (a, now) => proofView(make([a]), now).rows[0].due.over;
  const next = NOW + 86_400_000;
  assert.equal(over(agent('a', all('untested')), NOW), false);
  assert.equal(over(agent('a', all('untested')), next), true);
  assert.equal(over(agent('a', all('pass')), next), false);
});

test('実データ: 5項目がそろい、合格には証拠、例外には了承、全員に期限と次の一手がある', () => {
  assert.equal(new Set(data.agents.map((a) => a.id)).size, data.agents.length);
  for (const a of data.agents) {
    assert.deepEqual(Object.keys(a.checks), KEYS, a.id);
    assert.match(a.due, /^\d{4}-\d{2}-\d{2}$/);
    assert.ok(a.basis && a.route && a.next.length, a.id);
    for (const [k, c] of Object.entries(a.checks)) {
      assert.ok(['pass', 'fail', 'untested', 'waiting', 'exception'].includes(c.state) && c.note, `${a.id} ${k}`);
      if (c.state === 'pass') assert.ok(c.evidence?.length, `${a.id} ${k}: 合格に証拠が無い`);
      if (c.state === 'exception') assert.ok(c.ok_ref, `${a.id} ${k}: 例外に了承の記録が無い`);
    }
    if (a.connection === 'shared') assert.equal(a.checks[1].state, 'exception', a.id);
    if (a.connection === 'none') assert.notEqual(a.checks[1].state, 'pass', a.id);
  }
  assert.ok(data.excluded.every((e) => e.name && e.reason));
  assert.doesNotMatch(JSON.stringify(data), /[A-Za-z0-9_-]{48,}|https?:\/\//);
});
