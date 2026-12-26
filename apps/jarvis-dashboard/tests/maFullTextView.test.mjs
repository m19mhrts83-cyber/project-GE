import { test } from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {
  MA_FULL_CALLBACK,
  originalBodyConfirmed,
  mailDecisionAllowed,
  canReplyWithFullText,
  redactCredentials,
  bodyTextBlocks,
  buildFullTextView,
  splitBodyChunks,
} from "../lib/maFullTextView.ts";

test("短い本文は1ブロック・切り詰めなし", () => {
  const { chunks, truncated } = splitBodyChunks("松野様\nお世話になります。");
  assert.equal(chunks.length, 1);
  assert.equal(truncated, false);
});

test("長い本文は2800字以下のブロックに割り、全文を失わない", () => {
  const line = "あ".repeat(100);
  const body = Array.from({ length: 70 }, () => line).join("\n"); // 7069 字
  const { chunks, truncated } = splitBodyChunks(body);
  assert.equal(truncated, false);
  assert.ok(chunks.length >= 3);
  for (const c of chunks) assert.ok(c.length <= 2800);
  assert.equal(chunks.join(""), body);
});

test("改行のない長い1行も切って載せる", () => {
  const { chunks } = splitBodyChunks("x".repeat(6000));
  assert.deepEqual(chunks.map((c) => c.length), [2800, 2800, 400]);
});

test("上限を超えたら切り詰めて続きの案内を出す", () => {
  const blocks = bodyTextBlocks("y".repeat(13000), { moreUrl: "https://example.com/mail/1" });
  const last = blocks[blocks.length - 1];
  assert.equal(last.type, "context");
  assert.match(last.elements[0].text, /続き/);
});

test("空の本文は（本文なし）", () => {
  const blocks = bodyTextBlocks("");
  assert.equal(blocks.length, 1);
  assert.equal(blocks[0].text.text, "(本文なし)");
});

test("全文モーダル: メールは「返信する」で進める・チャットは閉じるだけ", () => {
  const base = {
    meta: { id: "abc123", channel: "C1", message_ts: "1.2" },
    who: "テスト商事 <担当>",
    subject: "見積の件",
    channelLabel: "メール",
    body: "本文です *太字にしない*",
    detailUrl: "https://example.com/mail/abc123",
  };
  const mail = buildFullTextView({ ...base, canReply: true });
  assert.equal(mail.callback_id, MA_FULL_CALLBACK);
  assert.equal(mail.submit.text, "返信する");
  assert.ok(mail.title.text.length <= 24);
  assert.deepEqual(JSON.parse(mail.private_metadata), base.meta);
  // 相手名の < > はエスケープ、本文は plain_text のまま
  assert.match(mail.blocks[0].text.text, /&lt;担当&gt;/);
  assert.ok(mail.blocks.some((b) => b.text?.type === "plain_text" && b.text.text.includes("*太字にしない*")));
  // 同じ view 内で action_id が重ならない
  const ids = mail.blocks.flatMap((b) => (b.elements || []).map((e) => e.action_id)).filter(Boolean);
  assert.equal(new Set(ids).size, ids.length);

  const chat = buildFullTextView({
    ...base,
    channelLabel: "Chatwork",
    canReply: false,
    app: { url: "https://www.chatwork.com/#!rid1", text: "Chatworkで返信" },
  });
  assert.equal(chat.submit, undefined);
  const chatIds = chat.blocks.flatMap((b) => (b.elements || []).map((e) => e.action_id)).filter(Boolean);
  assert.equal(new Set(chatIds).size, chatIds.length);
});


test("8001字超の原文と末尾条件を維持する", () => {
  const body = "  *原文*\n\n\n\n" + "あ".repeat(9000) + "末尾条件  ";
  const view = buildFullTextView({meta: {id: "fictional-643"}, who: "架空", subject: "架空",
    channelLabel: "メール", body, canReply: true, bodyConfirmed: true});
  const shown = view.blocks.filter(b => b.text?.type === "plain_text").map(b => b.text.text).join("");
  assert.equal(shown, body);
  assert.ok(view.submit);
});

test("原文欠落・旧8000字・途中切れは判断を止める", () => {
  for (const row of [
    {original_body: "", summary: "要約だけ"},
    {original_body: "x".repeat(8000)},
    {original_body: "partial", payload: {original_body_truncated: true}},
    {original_body: "partial", payload: {original_body_length: 9000}},
  ]) {
    assert.equal(originalBodyConfirmed(row), false);
    const view = buildFullTextView({meta: {id: "fictional-643"}, who: "架空", subject: "架空",
      channelLabel: "メール", body: row.original_body, bodyConfirmed: false, canReply: true});
    assert.equal(view.submit, undefined);
    assert.equal(view.title.text, "原文未確認");
    assert.ok(!JSON.stringify(view).includes("要約だけ"));
  }
  assert.ok(originalBodyConfirmed({original_body: "x".repeat(8000), payload: {original_body_complete: true, original_body_version: 2}}));
});

test("モーダル表示上限超過でも判断を止める", () => {
  const view = buildFullTextView({meta: {id: "fictional-643"}, who: "架空", subject: "架空",
    channelLabel: "メール", body: "x".repeat(13000), canReply: true});
  assert.equal(view.submit, undefined);
  assert.equal(view.title.text, "原文未確認");
});


test("境界の絵文字と字数メタデータを壊さない", () => {
  const body = "x".repeat(2799) + "😀" + "末尾";
  const {chunks} = splitBodyChunks(body);
  assert.equal(chunks.join(""), body);
  assert.ok(chunks.every(c => c.length <= 2800));
  assert.ok(originalBodyConfirmed({original_body: body, payload: {
    original_body_complete: true, original_body_length: Array.from(body).length}}));
});


test("旧3500字・8000字の誤った完全性の印を信用しない", () => {
  for (const size of [3500, 8000]) {
    assert.equal(originalBodyConfirmed({original_body: "x".repeat(size), payload: {
      original_body_complete: true, original_body_length: size}}), false);
  }
});

test("催促は受信原文の確認対象外で、返信の表示上限も受信本文だけに掛ける", () => {
  const reminder = {payload: {inquiry_reminder: {state: "ready"}}};
  assert.equal(originalBodyConfirmed(reminder), false);
  assert.equal(mailDecisionAllowed(reminder), true);
  assert.equal(canReplyWithFullText(reminder), true);
  assert.equal(mailDecisionAllowed({}), false);
  assert.equal(canReplyWithFullText({original_body: "x".repeat(12001)}), false);
  assert.equal(canReplyWithFullText({original_body: "x".repeat(9004)}), true);
});

test("原文表示でも秘密の行を伏せ、通常の末尾条件は保つ", () => {
  const body = "通常文\r\n認証コード: DUMMY-CODE\r\nPassword: DUMMY-PASS\r\nOTP:\r\nDUMMY-NEXT\r\n末尾条件";
  const redacted = redactCredentials(body);
  assert.equal(redacted, "通常文\r\n認証コード: 【伏せ：認証コード】\r\nPassword: 【伏せ：パスワード】\r\nOTP:\r\n【伏せ：認証コード】\r\n末尾条件");
  const blocks = bodyTextBlocks(body);
  assert.ok(!JSON.stringify(blocks).includes("DUMMY"));
  const view = buildFullTextView({meta: {id: "fictional-643"}, who: "架空", subject: "架空",
    channelLabel: "メール", body, canReply: true});
  assert.ok(!JSON.stringify(view).includes("DUMMY"));
});


test("共通の16例で値だけを伏せ、次行の番号と期限の両方を守る", () => {
  const cases = JSON.parse(readFileSync(new URL('./fixtures/mailCredentialRedaction.json', import.meta.url), 'utf8'));
  for (const [index, example] of cases.entries()) {
    assert.equal(redactCredentials(example.input), example.expected, `case ${index}`);
    assert.equal(redactCredentials(example.expected), example.expected, `idempotent ${index}`);
    const shown = bodyTextBlocks(example.input).map(block => block.text.text).join('');
    assert.equal(shown, example.expected, `display ${index}`);
  }
});
