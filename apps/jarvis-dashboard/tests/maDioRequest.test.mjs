import assert from "node:assert/strict";
import test from "node:test";
import {
  MA_DIO_ACTION_IDS,
  MA_DIO_REVISE_BLOCK,
  MA_DIO_REVISE_CALLBACK,
  MA_DIO_REVISE_INPUT,
  DIO_UNTHREADED_NOTE,
  dioActivityAfter,
  dioActivityReason,
  dioProposalBlocker,
  dioRecipientBlocker,
  dioSendRowBlocker,
  dioWatchDomain,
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

// ---- ［送る］の直前の守り（2027-01-03）。文・アドレスはすべて架空

test("閉じた要対応（見送り済み・対応済み）は送らない。未処理・後回しは通す", () => {
  assert.match(dioSendRowBlocker("skipped"), /見送り済み/);
  assert.match(dioSendRowBlocker("done"), /対応済み/);
  assert.equal(dioSendRowBlocker("pending"), "");
  assert.equal(dioSendRowBlocker("todoist"), "");
  assert.equal(dioSendRowBlocker(""), "");
});

test("宛先は元の差出人と同じ時だけ通す（違う・複数・確かめられないは止める）", () => {
  assert.equal(dioRecipientBlocker("架空 太郎 <Tanto@Example.invalid>", "tanto@example.invalid"), "");
  assert.match(dioRecipientBlocker("tanto@example.invalid", "betsu@example.invalid"), /違います/);
  assert.match(dioRecipientBlocker("tanto@example.invalid", "tanto@example.invalid, betsu@example.invalid"), /違います/);
  assert.match(dioRecipientBlocker("", "tanto@example.invalid"), /確かめられません/);
  assert.match(dioRecipientBlocker(null, "tanto@example.invalid"), /確かめられません/);
  assert.match(dioRecipientBlocker("tanto@example.invalid", "宛先なし"), /読めません/);
});

// 共用メールの見本は組み立てて作る（実在のアドレスを書かない）
const at = (name, domain) => `${name}@${domain}`;

test("会社のドメインは見る。だれでも使うメールはアドレスだけで見る", () => {
  assert.equal(dioWatchDomain("tanto@kaisha.example.invalid"), "kaisha.example.invalid");
  assert.equal(dioWatchDomain(at("Dareka", "Gmail.com")), "");
  assert.equal(dioWatchDomain(at("dareka", "yahoo.co.jp")), "");
  assert.equal(dioWatchDomain("こわれた"), "");
});

const q = { since: 1000, addresses: ["tanto@kaisha.example.invalid"], domain: "kaisha.example.invalid", threadIds: ["t1"] };
const mail = (over) => ({ id: "m", threadId: "tx", at: 2000, from: "", to: "", labels: [], box: "estate", ...over });

test("案の後の動き: 同じ宛先・同じ会社へ送った物で止まる（別スレッドでも）", () => {
  const same = dioActivityAfter([mail({ id: "a", labels: ["SENT"], to: "tanto@kaisha.example.invalid" })], q);
  assert.deepEqual(same, { kind: "sent", at: 2000, box: "estate", id: "a" });
  const dom = dioActivityAfter([mail({ id: "b", labels: ["SENT"], to: "別の人 <betsu@kaisha.example.invalid>", box: "admin" })], q);
  assert.equal(dom.kind, "sent");
  assert.equal(dom.box, "admin");
  assert.match(dioActivityReason(dom, "1/3 10:00"), /同じ宛先へこちらからメールを送っています（admin の送信済み）/);
});

test("案の後の動き: 相手からの新着・元のスレッドに増えた物で止まる", () => {
  const got = dioActivityAfter([mail({ id: "c", from: "担当 <tanto@kaisha.example.invalid>", labels: ["INBOX"] })], q);
  assert.equal(got.kind, "received");
  assert.match(dioActivityReason(got, "1/3 10:00"), /相手から新しいメールが届いています/);
  const inThread = dioActivityAfter([mail({ id: "d", threadId: "t1", from: "dareka@hoka.example.invalid", labels: ["INBOX"] })], q);
  assert.equal(inThread.kind, "received");
  const mine = dioActivityAfter([mail({ id: "e", threadId: "t1", labels: ["SENT"], to: "dareka@hoka.example.invalid" })], q);
  assert.equal(mine.kind, "sent");
});

test("案の後の動き: 案より前・下書き・関係ない相手は数えない。複数あればいちばん古い物", () => {
  assert.equal(dioActivityAfter([mail({ at: 999, labels: ["SENT"], to: "tanto@kaisha.example.invalid" })], q), null);
  assert.equal(dioActivityAfter([mail({ labels: ["DRAFT"], to: "tanto@kaisha.example.invalid", threadId: "t1" })], q), null);
  assert.equal(dioActivityAfter([mail({ labels: ["SENT"], to: "dareka@hoka.example.invalid" })], q), null);
  assert.equal(dioActivityAfter([mail({ from: "dareka@hoka.example.invalid", labels: ["INBOX"] })], q), null);
  // 共用のメールはドメインでは見ない
  const shared = { since: 1000, addresses: [at("dareka", "gmail.com")], domain: dioWatchDomain(at("dareka", "gmail.com")), threadIds: [] };
  assert.equal(dioActivityAfter([mail({ labels: ["SENT"], to: at("betsu", "gmail.com") })], shared), null);
  const first = dioActivityAfter(
    [mail({ id: "late", at: 5000, labels: ["SENT"], to: "tanto@kaisha.example.invalid" }), mail({ id: "early", at: 3000, from: "tanto@kaisha.example.invalid" })],
    q,
  );
  assert.equal(first.id, "early");
});

test("スレッドに付かない案は確認の窓に一言出る。止めた理由を出してもボタンは残る", () => {
  const confirmOf = (blocks) => blocks.find((b) => b.type === "actions").elements[0].confirm.text.text;
  const plain = dioProposalBlocks({ id: "gha-x", who: "架空", round: 1, proposal });
  assert.ok(!confirmOf(plain).includes(DIO_UNTHREADED_NOTE));
  const un = dioProposalBlocks({ id: "gha-x", who: "架空", round: 1, proposal: { ...proposal, unthreaded: true } });
  assert.ok(confirmOf(un).includes(DIO_UNTHREADED_NOTE));
  assert.ok(confirmOf(un).length <= 300);
  assert.equal(dioStateOf({ dio: { status: "proposed", proposal: { ...proposal, unthreaded: true } } }).proposal.unthreaded, true);
  assert.equal(dioStateOf({ dio: { status: "proposed", proposal } }).proposal.unthreaded, false);
  const stopped = dioProposalBlocks({ id: "gha-x", who: "架空", round: 1, proposal, notice: "⛔ 送信を止めました" });
  assert.ok(stopped.some((b) => b.type === "section" && b.text.text.includes("送信を止めました")));
  assert.ok(stopped.some((b) => b.type === "actions"));
});
