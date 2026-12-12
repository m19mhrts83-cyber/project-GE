import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mailboxAccount, threadIdForSend, accountBadge } from '../lib/mailbox.ts';

test('m19m 宛でもメールがある受信箱は admin', () => {
  assert.equal(mailboxAccount({ account: 'm19m', payload: { mailbox_account: 'admin' } }), 'admin');
  assert.equal(mailboxAccount({ account: 'estate', payload: {} }), 'estate');
  assert.equal(mailboxAccount({ account: null, payload: null }), 'admin');
});

test('m19m 名義で送る時は admin のスレッド ID を付けない', () => {
  const row = { account: 'm19m', payload: { mailbox_account: 'admin' }, gmail_thread_id: 'T1' };
  assert.equal(threadIdForSend(row, 'm19m'), null);
  assert.equal(threadIdForSend(row, 'admin'), 'T1');
  assert.equal(threadIdForSend({ account: 'admin', payload: {}, gmail_thread_id: 'T1' }, 'admin'), 'T1');
  assert.equal(threadIdForSend({ account: 'admin', payload: {}, gmail_thread_id: null }, 'admin'), null);
});

test('宛先ラベルは m19m・estate だけ', () => {
  assert.equal(accountBadge('m19m'), '宛先: m19m');
  assert.equal(accountBadge('admin'), null);
  assert.equal(accountBadge(null), null);
});

import { needsReviewLabel, reviewCaution, NEEDS_REVIEW_LABEL, SPOOF_REVIEW_LABEL } from '../lib/triageStatus.ts';

test('支払い・漏えいで上げた通知はなりすましの文言と注意文', () => {
  assert.equal(needsReviewLabel({ must_see: 'payment' }), SPOOF_REVIEW_LABEL);
  assert.equal(needsReviewLabel({ must_see: 'leak' }), SPOOF_REVIEW_LABEL);
  assert.equal(needsReviewLabel({ must_see: 'deadline' }), NEEDS_REVIEW_LABEL);
  assert.equal(needsReviewLabel(null), NEEDS_REVIEW_LABEL);
  assert.equal(reviewCaution({ caution: ' 注意 ' }), '注意');
  assert.equal(reviewCaution({}), '');
});
