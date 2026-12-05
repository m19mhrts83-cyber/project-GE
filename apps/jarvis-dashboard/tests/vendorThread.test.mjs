// 業者開拓のやり取りスレッド（2026-12-04 松野さん依頼）。テストデータは架空。
import assert from "node:assert/strict";
import test from "node:test";
import { cleanMailBody, countMyReplies, foldedNote, isSharedSender, toCommItems } from "../lib/vendorThread.ts";

const REPLY = `松野　様

みどり不動産の山田でございます。
現時点ではご紹介が難しい状況です。

-----------------------------------------------------------------------
みどり不動産株式会社
TEL：000-000-0000
-----------------------------------------------------------------------

-----Original Message-----
From: 松野真治 <me@example.invalid>
Sent: Thursday, November 26, 2026 9:14 AM
Subject: お問い合わせ

戸建て物件の情報提供のお願い
`;

test("引用（Original Message 以降）と署名を外す（Python 版と同じ規則）", () => {
  const c = cleanMailBody(REPLY);
  assert.match(c.text, /ご紹介が難しい状況です/);
  assert.doesNotMatch(c.text, /Original Message|戸建て物件|TEL/);
  assert.ok(c.quotedLines > 0 && c.signatureLines > 0);
  assert.match(foldedNote(c), /省略$/);
});

test("Gmail 日本語の引用ヘッダと > 行を外す", () => {
  const c = cleanMailBody("ありがとうございます。\n\n2026年12月3日(水) 10:00 松野真治 <me@example.invalid>:\n> 引用");
  assert.equal(c.text, "ありがとうございます。");
});

const m = (id, day, direction, body = "本文", subject = `件名${id}`) => ({
  id,
  at: new Date(Date.UTC(2026, 11, day, 0, 0)).toISOString(),
  direction,
  subject,
  body,
});

test("最初の問合せは返信に数えない", () => {
  assert.equal(countMyReplies([m("a", 1, "outbound"), m("b", 2, "inbound"), m("c", 3, "outbound")]), 1);
  assert.equal(countMyReplies([m("a", 1, "outbound")]), 0);
});

test("CommItem（パートナーのやり取りと同じ形）に新しい順で並べ、メルマガと二重配信を外す", () => {
  const items = toCommItems([
    m("a", 1, "outbound", "問合せ"),
    m("b", 2, "inbound", "本メールでは、知っておきたい情報をお届けします。"),
    m("c", 3, "inbound", REPLY),
    m("d", 3, "inbound", REPLY, "件名c"),
    m("e", 4, "outbound", "返事"),
  ]);
  assert.deepEqual(
    items.map((i) => i.id),
    ["e", "c", "a"],
  );
  assert.equal(items[0].channel, "gmail");
  assert.equal(items[0].direction, "outbound");
  assert.match(items[1].body_text, /（過去メールの引用 \d+ 行・署名 \d+ 行を省略）$/);
});

test("共用の自動配信アドレスはスレッドを作らない", () => {
  assert.equal(isSharedSender("noreplyto@portal.example.invalid"), true);
  assert.equal(isSharedSender("no-reply@example.invalid"), true);
  assert.equal(isSharedSender("info@example.invalid"), false);
});
