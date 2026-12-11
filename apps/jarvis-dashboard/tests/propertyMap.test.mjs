import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { applyFilters, countByMuni, jstMonth, makeProjection, mapPoints, median, parseFilters, shadeStep } from '../lib/propertyMap.ts';

const row = (id, extra = {}) => ({
  property_id: id, address_raw: 'x', pref_code: '23', pref_name: '愛知県', muni_code: '23114', city_name: '名古屋市', ward_name: '緑区',
  town: null, block: null, addr_precision: 'chome', lat: null, lon: null, property_type: 'kodate', structure: null, built_ym: null,
  land_m2: null, bldg_m2: null, scope: 'target', is_test: true, first_observed_at: '2026-10-01T00:00:00Z', obs_count: 1,
  observed_at: '2026-10-01T00:00:00Z', asking_price_jpy: 6_000_000, verdict: 'ask', verdict_reason: null, listing_url: null, ...extra,
});
const hist = (id, at) => ({ property_id: id, obs_id: 1, observed_at: at, kind: 'first', asking_price_jpy: null, price_diff_jpy: null, verdict: 'ask', prev_verdict: null, verdict_reason: null, field_sources: {} });

test('絞り込みの値は決まった物だけ受ける', () => {
  assert.deepEqual(parseFilters({ pref: '13', month: '2026-1', price: 'x', verdict: 'ask', type: 'kodate' }),
    { pref: '', month: '', price: '', verdict: 'ask', type: 'kodate' });
});

test('調査月は JST。その月に調査があった物件だけ残る', () => {
  assert.equal(jstMonth('2026-09-30T16:00:00Z'), '2026-10');
  const rows = [row('a'), row('b')];
  const h = [hist('a', '2026-09-30T16:00:00Z'), hist('b', '2026-09-29T00:00:00Z')];
  assert.deepEqual(applyFilters(rows, h, parseFilters({ month: '2026-10' })).map((r) => r.property_id), ['a']);
});

test('価格が空の物件は価格帯で外れる（0 として扱わない）。都道府県・判定・種別', () => {
  const rows = [row('a'), row('b', { asking_price_jpy: null }), row('c', { pref_code: '21', asking_price_jpy: 3_000_000, verdict: 'pass' })];
  assert.deepEqual(applyFilters(rows, [], parseFilters({ price: '500-1000' })).map((r) => r.property_id), ['a']);
  assert.deepEqual(applyFilters(rows, [], parseFilters({ price: 'u500' })).map((r) => r.property_id), ['c']);
  assert.deepEqual(applyFilters(rows, [], parseFilters({ pref: '21' })).map((r) => r.property_id), ['c']);
  assert.deepEqual(applyFilters(rows, [], parseFilters({ verdict: 'pass' })).map((r) => r.property_id), ['c']);
  assert.equal(applyFilters(rows, [], parseFilters({ type: 'ap' })).length, 0);
});

test('点は番地まである物件だけ', () => {
  const rows = [row('a', { addr_precision: 'lot', lat: 35, lon: 137 }), row('b', { addr_precision: 'chome', lat: null, lon: null }), row('c', { addr_precision: 'lot' })];
  assert.deepEqual(mapPoints(rows).map((r) => r.property_id), ['a']);
  assert.equal(countByMuni(rows).get('23114'), 3);
});

test('中央値・塗りの段', () => {
  assert.equal(median([3, 1, 2]), 2);
  assert.equal(median([1, 2, 3, 4]), 2.5);
  assert.equal(median([]), null);
  assert.equal(shadeStep(0, 5), 0);
  assert.equal(shadeStep(5, 5), 4);
  assert.equal(shadeStep(1, 5), 1);
});

test('境界ファイル: 東海3県の140市区町村が全部あり、投影は北を上にする', () => {
  const geo = JSON.parse(readFileSync(new URL('../data/tokaiMunicipalities.json', import.meta.url), 'utf8'));
  const codes = geo.features.map((f) => f.properties.code);
  assert.equal(new Set(codes).size, 140);
  assert.ok(codes.every((c) => /^(21|23|24)\d{3}$/.test(c)));
  assert.ok(codes.includes('23114'));
  const p = makeProjection(geo.features, 640);
  assert.ok(p.height > 300 && p.height < 1600);
  const [, yNorth] = p.project(136.9, 36.0);
  const [, ySouth] = p.project(136.9, 34.5);
  assert.ok(yNorth < ySouth);
});
