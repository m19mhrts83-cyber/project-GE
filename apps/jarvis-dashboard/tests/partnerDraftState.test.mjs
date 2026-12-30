import test from 'node:test';
import assert from 'node:assert/strict';
import { partnerCloudAvailable, shouldStartPartnerDraft, preservePartnerDraft } from '../lib/partnerDraftState.ts';
test('start only after a reply target with full text is selected and draft is empty', () => {
 assert.equal(shouldStartPartnerDraft('partner','pending','全文',''), true);
 assert.equal(shouldStartPartnerDraft('partner','pending','全文','編集中'), false);
 assert.equal(shouldStartPartnerDraft('partner','sent','全文',''), false);
 assert.equal(shouldStartPartnerDraft('partner','pending','',''), false);
});
test('cloud requires missing heartbeat, all-provider failure, or more than two minutes', () => {
 const t=Date.parse('2026-12-30T00:00:00Z');
 assert.equal(partnerCloudAvailable('running',new Date(t).toISOString(),true,t+120000),false);
 assert.equal(partnerCloudAvailable('running',new Date(t).toISOString(),true,t+120001),true);
 assert.equal(partnerCloudAvailable('queued',new Date(t).toISOString(),false,t),true);
 assert.equal(partnerCloudAvailable('error',new Date(t).toISOString(),true,t),true);
});
test('candidate cannot replace existing or newly typed draft',()=>{
 assert.equal(preservePartnerDraft('手入力の文','AI案'),'手入力の文');
 assert.equal(preservePartnerDraft('','AI案'),'AI案');
});
