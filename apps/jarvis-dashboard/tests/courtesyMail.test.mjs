import test from 'node:test';
import assert from 'node:assert/strict';
import { isCourtesyOnly } from '../lib/courtesyMail.ts';
import { shouldStartPartnerDraft } from '../lib/partnerDraftState.ts';

// 文面はすべて架空
const yes = [
  '架空 太郎 様\n\nかしこまりました。\n1/15 10:00 よろしくお願いいたします。\n\n見本商会 山田',
  '架空様\nお世話になります。\nご質問の件、ご教示頂きありがとうございました。\n引き続き募集させて頂きます。\n\n株式会社見本\n山田',
  'ご確認、ありがとうございます。',
  '承知しました。\n\n-----Original Message-----\nFrom: x\n資料を送っていただけますか？',
  '<details><summary>本文</summary>\n2026/01/05 10:00 mihon 承知しました！ありがとうございます！\n</details>',
];
const no = [
  '',
  '資料を送っていただけますか？',
  'ありがとうございます。1点ご確認ですが、契約はお済みでしょうか。',
  'ありがとうございました。必要書類を金曜までにお送りください。',
  '承知しました。請求書は別で私にいただけますでしょうか。',
  'ご返信ありがとうございます。\nそれでは見積もりの対応をお願いできますか？',
  '了解しました。明日あたりに現地へ入って写真を撮り、できた所から順に共有します。一部は週明けです。',
  'ご登録ありがとうございます。以下のURLよりログインのうえ、サービスをご利用ください。',
  'お電話ありがとうございました。\n先ほどの水道の件、業者が物件を間違えていたという事でした。',
];
test('お礼・了解だけのメールに当たる', () => { for (const b of yes) assert.equal(isCourtesyOnly(b), true, b); });
test('質問・依頼・用件が残るメールには当たらない', () => { for (const b of no) assert.equal(isCourtesyOnly(b), false, b); });
test('お礼・了解だけなら自動で始めない。用件があれば今までどおり始める', () => {
  assert.equal(shouldStartPartnerDraft('partner', 'pending', yes[0], ''), false);
  assert.equal(shouldStartPartnerDraft('partner', 'pending', no[1], ''), true);
});
