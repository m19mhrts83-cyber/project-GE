import assert from "node:assert/strict";
import test from "node:test";
import { captainKey, faceFor, sendSlackAsCaptain } from "../lib/slackCaptain.ts";

// 仮の値（本物の Webhook ではない）
const HOOK = "https://hooks.slack.com/services/TEST/TEST/ops";

function fake({ scopes = "chat:write,chat:write.customize", post = { ok: true }, history = { ok: true, messages: [] } } = {}) {
  const calls = [];
  const f = async (url, init = {}) => {
    calls.push({ url: String(url), body: init.body ? JSON.parse(init.body) : null });
    const u = String(url);
    if (u.endsWith("auth.test")) return new Response(JSON.stringify({ ok: true }), { headers: { "x-oauth-scopes": scopes } });
    const out = u.endsWith("chat.postMessage") ? post : u.includes("conversations.history") ? history : "ok";
    if (out instanceof Error) throw out;
    return new Response(typeof out === "string" ? out : JSON.stringify(out));
  };
  return { f, calls, urls: () => calls.map((c) => c.url) };
}

// 権限ありはトークンごとに覚えるので、ケースごとに別の仮トークンを使う
let n = 0;
const env = () => ({ SLACK_BOT_TOKEN: `xoxb-test-${n++}`, SLACK_WEBHOOK_AI_TEAM_OPS: HOOK });

test("rooms without a captain go to 000", () => {
  assert.equal(faceFor("312").username, "ラス隊長");
  assert.equal(faceFor("S9").username, "ペド隊長");
  for (const who of ["000", "211", "715", "814", "", undefined, "復旧窓口"]) assert.equal(captainKey(who), "000", String(who));
});

test("posts with the captain face to the webhook's channel", async () => {
  const s = fake();
  assert.equal(await sendSlackAsCaptain(HOOK, "本文", "814", { fetch: s.f, env: env() }), true);
  const body = s.calls.at(-1).body;
  assert.equal(body.channel, "C0C88A6CWQH");
  assert.equal(body.username, "シャア大佐");
  assert.ok(body.icon_url.startsWith("https://avatars.slack-edge.com/"));
  assert.ok(!s.urls().includes(HOOK));
});

test("before the permission, and on definite failures, the webhook is used", async () => {
  for (const opts of [{ scopes: "chat:write" }, { post: { ok: false, error: "not_in_channel" } }]) {
    const s = fake(opts);
    assert.equal(await sendSlackAsCaptain(HOOK, "t", "000", { fetch: s.f, env: env() }), true);
    assert.equal(s.urls().at(-1), HOOK);
    assert.deepEqual(s.calls.at(-1).body, { text: "t" });
  }
});

test("no token or unknown destination: webhook only", async () => {
  for (const e of [{ SLACK_WEBHOOK_AI_TEAM_OPS: HOOK }, { SLACK_BOT_TOKEN: "xoxb-x" }, { ...env(), JARVIS_SLACK_CAPTAIN_DISABLE: "1" }]) {
    const s = fake();
    await sendSlackAsCaptain(HOOK, "t", "000", { fetch: s.f, env: e });
    assert.deepEqual(s.urls(), [HOOK]);
  }
});

test("ambiguous failure: check history, never double post", async () => {
  const timeout = new Error("timeout");
  const found = fake({ post: timeout, history: { ok: true, messages: [{ text: "a &amp; b" }] } });
  assert.equal(await sendSlackAsCaptain(HOOK, "a & b", "000", { fetch: found.f, env: env() }), true);
  assert.ok(!found.urls().includes(HOOK));

  const absent = fake({ post: timeout });
  assert.equal(await sendSlackAsCaptain(HOOK, "t", "000", { fetch: absent.f, env: env() }), true);
  assert.equal(absent.urls().at(-1), HOOK);

  const unreadable = fake({ post: timeout, history: { ok: false } });
  assert.equal(await sendSlackAsCaptain(HOOK, "t", "000", { fetch: unreadable.f, env: env() }), false);
  assert.ok(!unreadable.urls().includes(HOOK));
});
