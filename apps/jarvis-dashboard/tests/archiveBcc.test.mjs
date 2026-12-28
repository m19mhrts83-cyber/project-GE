import test from 'node:test';
import assert from 'node:assert/strict';
import { ARCHIVE_BCC, archiveBcc, assertDraftArchiveBcc } from '../lib/gmail/archiveBcc.ts';

test('adds archive only for business/legacy personal senders', () => {
  assert.equal(archiveBcc('estate', 'recipient@example.com'), ARCHIVE_BCC);
  assert.equal(archiveBcc('m19m', 'recipient@example.com'), '');
  assert.equal(archiveBcc('admin', 'recipient@example.com'), '');
});
test('checks To Cc Bcc with case and display names', () => {
  const archive = `"Archive, Copy" <${ARCHIVE_BCC.toUpperCase()}>`;
  assert.equal(archiveBcc('estate', archive), '');
  assert.equal(archiveBcc('estate', 'recipient@example.com', archive), '');
  assert.equal(archiveBcc('estate', 'recipient@example.com', '', archive), archive);
  assert.equal(archiveBcc('estate', 'recipient@example.com', '', 'Other <other@example.com>'), `Other <other@example.com>, ${ARCHIVE_BCC}`);
});
test('a quoted display name is not a recipient', () => {
  assert.equal(archiveBcc('estate', `"${ARCHIVE_BCC}" <other@example.com>`), ARCHIVE_BCC);
});
test('saved drafts fail closed and support folded recipient headers', () => {
  assert.throws(() => assertDraftArchiveBcc('estate', 'To: recipient@example.com\r\n\r\nBody'), /archive_bcc_missing/);
  assert.doesNotThrow(() => assertDraftArchiveBcc('estate', `To: recipient@example.com,\r\n Archive <${ARCHIVE_BCC}>\r\n\r\nBody`));
  assert.doesNotThrow(() => assertDraftArchiveBcc('estate', `To: recipient@example.com\r\nBcc: ${ARCHIVE_BCC}\r\n\r\nBody`));
});

test('angle brackets inside quoted display names are ignored', () => {
 assert.equal(archiveBcc('estate', `"Copy <${ARCHIVE_BCC}>" <other@example.com>`), ARCHIVE_BCC);
});
