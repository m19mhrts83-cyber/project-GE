import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  isMaMgmtAction, mgmtRoutePayload, mgmtSenderKey, receivedAtMs, sentReplyOf, withSenderChoice,
} from "../lib/maMgmtRoute.ts";

const read = (p) => readFileSync(new URL(`../lib/${p}`, import.meta.url), "utf8");
const at = "2026-12-29T00:00:00.000Z";

test("差出人の鍵は Python と同じ（小文字のアドレス、無ければ folder）", () => {
  assert.equal(mgmtSenderKey({ from_email: "架空 <Tanto@Kanri.Example>" }), "tanto@kanri.example");
  assert.equal(mgmtSenderKey({ from_email: '"a@b.example" <c@d.example>' }), "c@d.example");
  assert.equal(mgmtSenderKey({ from_email: "", folder: "f1" }), "folder:f1");
  assert.equal(mgmtSenderKey({}), "");
});

test("人の決定はほかの差出人を消さずに足す。壊れた値は上書きしない", () => {
  const a = withSenderChoice(null, "a@x.example", "consult", at);
  const b = JSON.parse(withSenderChoice(a, "b@x.example", "mgmt", at));
  assert.deepEqual(Object.keys(b.senders), ["a@x.example", "b@x.example"]);
  assert.equal(b.senders["b@x.example"].to, "mgmt");
  assert.throws(() => withSenderChoice("{壊れ", "a@x.example", "mgmt", at));
});

test("戻す・移す: 出した印を外し、開いている案だけ閉じる", () => {
  const src = { keep: 1, slack_ma_posted_at: "x", slack_ma_pending: {}, dio: { status: "proposed", proposal: { body: "b" } } };
  const back = mgmtRoutePayload(src, "mgmtback", at);
  assert.deepEqual(back.mgmt_route, { status: "returned", at });
  assert.equal(back.keep, 1);
  assert.ok(!("slack_ma_posted_at" in back) && !("slack_ma_pending" in back));
  assert.equal(back.dio.status, "dismissed");
  assert.equal(src.dio.status, "proposed");
  const move = mgmtRoutePayload({ dio: { status: "sent" } }, "mgmtmove", at);
  assert.equal(move.mgmt_route.status, "requested");
  assert.equal(move.dio.status, "sent");
  assert.ok(isMaMgmtAction("mgmtback") && !isMaMgmtAction("dio"));
});

test("返信済みの見分け", () => {
  const since = receivedAtMs("2026/12/29 09:00");
  assert.equal(since, Date.parse("2026-12-29T09:00:00+09:00"));
  assert.equal(receivedAtMs("不明"), null);
  const q = { to: ["t@x.example"], since, subject: "架空の件名", threadId: "g1" };
  const s = { id: "s", threadId: "zz", at: since + 1, to: "T <t@x.example>", subject: "Re: 架空の件名" };
  assert.ok(sentReplyOf([s], q));
  assert.ok(sentReplyOf([{ ...s, subject: "別", threadId: "g1" }], q));
  for (const no of [{ subject: "別" }, { subject: "Fwd: 架空の件名" }, { to: "o@x.example" }, { at: since - 1 }]) {
    assert.equal(sentReplyOf([{ ...s, ...no }], q), null);
  }
});

test("［送る］は、返信済みの確かめが済んでから。確かめられない時は送らない", () => {
  const src = read("maDioSlack.ts");
  const check = src.indexOf("await checkSentReply(");
  const unknown = src.indexOf('check.state === "unknown"');
  const sent = src.indexOf('check.state === "sent"');
  const send = src.indexOf('applyMailActionSlack(id, "reply"');
  assert.ok(check > 0 && check < unknown && unknown < sent && sent < send);
});

test("ボタンの値を受け取れる", () => {
  assert.match(read("mailActionSlackInteract.ts"), /mgmtback\|mgmtmove\):/);
});
