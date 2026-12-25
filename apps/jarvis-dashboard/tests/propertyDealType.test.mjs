import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dealTypeCell } from '../lib/propertyDealType.ts';

// アイテム481（12/24 松野さん「元付との調整のほうが確度高い」）: 判断ページの「取引態様」の欄

test('専任・専属専任・売主は「元付（確度高）」と出どころ', () => {
  assert.equal(
    dealTypeCell({ deal_type: '専任媒介', deal_type_mark: '元付（確度高）', deal_type_source: '元メールの本文' }),
    '専任媒介 → 元付（確度高）〔元メールの本文〕',
  );
  assert.equal(dealTypeCell({ deal_type: '売主' }), '売主 → 元付（確度高）');
  assert.equal(dealTypeCell({ deal_type: '専属専任媒介' }), '専属専任媒介 → 元付（確度高）');
});

test('一般・仲介は「元付を探す」', () => {
  assert.equal(dealTypeCell({ deal_type: '一般媒介' }), '一般媒介 → 元付を探す');
  assert.equal(dealTypeCell({ deal_type: '仲介（区分不明）' }), '仲介（区分不明） → 元付を探す');
});

test('未記載は何を見て取れなかったか', () => {
  assert.equal(
    dealTypeCell({ deal_type: '未記載', deal_type_note: '元メールの本文に「取引態様」の欄も無い' }),
    '未記載（元メールの本文に「取引態様」の欄も無い）',
  );
});

test('114 の調べに取引態様が無い古い行は欄を出さない・タグは消す', () => {
  assert.equal(dealTypeCell({}), null);
  assert.equal(dealTypeCell({ deal_type: '<b>一般媒介</b>' }), '一般媒介 → 元付を探す');
});

test('判断ページの表に「取引態様」の行がある（ハザードの差し込み位置より後ろ）', () => {
  const lib = readFileSync(new URL('../lib/propertyGateAction.ts', import.meta.url), 'utf8');
  assert.match(lib, /dealTypeCell\(pv\)/);
  assert.match(lib, /\["問合せ経路", pick\("inquiry_action"\)\],\n\s+\.\.\.\(dealTypeRow \? \[dealTypeRow\] : \[\]\),/);
});
