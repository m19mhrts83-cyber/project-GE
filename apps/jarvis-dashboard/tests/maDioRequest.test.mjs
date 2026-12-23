import assert from "node:assert/strict";
import test from "node:test";
import {
  MA_DIO_ACTION_IDS,
  MA_DIO_REVISE_BLOCK,
  MA_DIO_REVISE_CALLBACK,
  MA_DIO_REVISE_INPUT,
  dioProposalBlocker,
  dioProposalBlocks,
  dioRequestBlocker,
  dioRequestedCardBlocks,
  dioSentLine,
  dioReviseNoteOf,
  dioReviseView,
  dioStateOf,
  isMaDioAction,
  parseDioReviseMeta,
} from "../lib/maDioRequest.ts";

// 文はすべて架空
const proposal = {
  draft_id: "d1",
  account: "estate",
  from: "me@example.invalid",
  to: "tanto@example.invalid",
  subject: "Re: ご相談",
  body: "架空の返信案です。\nよろしくお願いいたします。",
  msg_ts: "20.5",
  draft_open: "https://mail.example.invalid/d1",
  note: "まず数を聞く",
  at: "2026-12-23T00:00:00Z",
};
const state = (status, extra = {}) =>
  dioStateOf({ dio: { status, round: 1, channel: "C1", card_ts: "10.1", thread_ts: "9.0", proposal, ...extra } });

test("payload.dio を読む（無い・形が違う・知らない状態は null）", () => {
  assert.equal(dioStateOf(null), null);
  assert.equal(dioStateOf({}), null);
  assert.equal(dioStateOf({ dio: { status: "nazo" } }), null);
  const d = state("proposed");
  assert.equal(d.status, "proposed");
  assert.equal(d.proposal.to, "tanto@example.invalid");
  assert.equal(dioStateOf({ dio: { status: "queued" } }).proposal, null);
});

test("依頼: 返信済み・チャット・依頼中・案あり の時は頼めない。見送り・失敗の後は頼める", () => {
  assert.equal(dioRequestBlocker("pending", "mail", null), "");
  assert.match(dioRequestBlocker("sent", "mail", null), /返信済み/);
  assert.match(dioRequestBlocker("pending", "chat", null), /チャット/);
  assert.match(dioRequestBlocker("pending", "mail", state("queued")), /依頼済み/);
  assert.match(dioRequestBlocker("pending", "mail", state("handed")), /依頼済み/);
  assert.match(dioRequestBlocker("pending", "mail", state("revise_queued")), /直している/);
  assert.match(dioRequestBlocker("pending", "mail", state("proposed")), /案が/);
  assert.equal(dioRequestBlocker("pending", "mail", state("dismissed")), "");
  assert.equal(dioRequestBlocker("pending", "mail", state("failed")), "");
});

test("案のボタン: いちばん新しい案のメッセージでだけ動く", () => {
  assert.equal(dioProposalBlocker(state("proposed"), "20.5"), "");
  assert.match(dioProposalBlocker(state("proposed"), "15.0"), /古い案/);
  assert.match(dioProposalBlocker(state("proposed"), ""), /古い案/);
  assert.match(dioProposalBlocker(state("sent"), "20.5"), /送信済み/);
  assert.match(dioProposalBlocker(state("dismissed"), "20.5"), /見送り済み/);
  assert.match(dioProposalBlocker(state("revise_queued"), "20.5"), /直している/);
  assert.match(dioProposalBlocker(state("handed"), "20.5"), /操作できません/);
  assert.match(dioProposalBlocker(null, "20.5"), /見つかりません/);
  assert.match(dioProposalBlocker(state("proposed", { proposal: { ...proposal, body: " " } }), "20.5"), /空/);
});

test("依頼後のカード: ディオのボタンだけ外し、ほかのボタンは残す。2回やっても1行だけ", () => {
  const card = [
    { type: "section", text: { type: "mrkdwn", text: "x" } },
    {
      type: "actions",
      block_id: "ma_actions_1",
      elements: [
        { type: "button", action_id: "mail_action_reply", value: "ma:reply:id-000001" },
        { type: "button", action_id: MA_DIO_ACTION_IDS.dio, value: "ma:dio:id-000001" },
      ],
    },
  ];
  const once = dioRequestedCardBlocks(card, "12/23 10:00");
  const acts = once.find((b) => b.type === "actions");
  assert.deepEqual(acts.elements.map((e) => e.action_id), ["mail_action_reply"]);
  assert.match(once.at(-1).elements[0].text, /依頼しました（12\/23 10:00）/);
  const twice = dioRequestedCardBlocks(once, "12/23 11:00");
  assert.equal(twice.filter((b) => b.block_id === "ma_dio_note").length, 1);
  assert.deepEqual(dioRequestedCardBlocks(null, "x").length, 1);
});

test("案のメッセージ: 送る（確認つき）・直す・見送る・Gmailで開く。本文の ``` は崩さない", () => {
  const blocks = dioProposalBlocks({ id: "id-000001", who: "テスト管理", round: 2, proposal: { ...proposal, body: "a```b" } });
  assert.match(blocks[0].text.text, /第2案/);
  assert.equal(blocks[1].text.text, "```a'''b```");
  const els = blocks.find((b) => b.type === "actions").elements;
  assert.deepEqual(
    els.map((e) => e.value || e.url),
    ["ma:diosend:id-000001", "ma:diorevise:id-000001", "ma:dioskip:id-000001", proposal.draft_open],
  );
  assert.equal(els[0].confirm.confirm.text, "送信する");
  assert.match(els[0].confirm.text.text, /tanto@example\.invalid/);
  assert.ok(els[0].confirm.text.text.length <= 300);
  assert.ok(!("confirm" in els[1]));
});

test("案のメッセージ: 結果を渡すとボタンが無くなる", () => {
  const blocks = dioProposalBlocks({ id: "id-000001", who: "x", round: 1, proposal, done: "✅ *送信しました*" });
  assert.ok(!blocks.some((b) => b.type === "actions"));
  assert.equal(blocks.at(-1).text.text, "✅ *送信しました*");
});

test("直しの窓: メタと入力を読む", () => {
  const view = dioReviseView({ id: "id-000001", channel: "C1", message_ts: "20.5" });
  assert.equal(view.callback_id, MA_DIO_REVISE_CALLBACK);
  assert.deepEqual(parseDioReviseMeta(view.private_metadata), { id: "id-000001", channel: "C1", message_ts: "20.5" });
  assert.equal(parseDioReviseMeta("{}"), null);
  assert.equal(parseDioReviseMeta("x"), null);
  const submitted = { state: { values: { [MA_DIO_REVISE_BLOCK]: { [MA_DIO_REVISE_INPUT]: { value: " もっと短く " } } } } };
  assert.equal(dioReviseNoteOf(submitted), "もっと短く");
  assert.equal(dioReviseNoteOf({}), "");
});

test("アクション名の見分け", () => {
  assert.ok(isMaDioAction("dio") && isMaDioAction("diosend") && isMaDioAction("diorevise") && isMaDioAction("dioskip"));
  assert.ok(!isMaDioAction("reply") && !isMaDioAction("toString"));
});

test("案を出した場所を読む。送った後の1行は「送信済み 日時・経路」", () => {
  assert.equal(state("proposed").proposal.external_thread, false);
  const ext = state("proposed", { proposal: { ...proposal, channel: "C9", thread_ts: "5.5", external_thread: true } });
  assert.deepEqual([ext.proposal.channel, ext.proposal.thread_ts, ext.proposal.external_thread], ["C9", "5.5", true]);
  assert.match(dioSentLine("12/23 18:40", "me@example.invalid"), /^送信済み 12\/23 18:40・Gmail（me@example\.invalid）/);
});
