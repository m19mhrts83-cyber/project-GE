import assert from "node:assert/strict";
import test from "node:test";
import {
  IMSEND_EXPIRE_MIN,
  MA_IMSEND_ACTION_ID,
  chatDraftHowTo,
  imsendButton,
  imsendQueuedBlocks,
  chatDraftMsgRef,
  isImessageChannel,
  phonesFromChatIds,
  plainDraftMessage,
  smsPageHtml,
  smsUrl,
} from "../lib/maChatDraftCopy.ts";

test("本文だけのメッセージ: 見出し・``` を足さず、mrkdwn とリンク展開を切る", () => {
  const m = plainDraftMessage("  水田様\nお世話になります。<a> & 承知しました。\n");
  assert.equal(m.text, "水田様\nお世話になります。&lt;a&gt; &amp; 承知しました。");
  assert.equal(m.mrkdwn, false);
  assert.equal(m.unfurl_links, false);
  assert.ok(!m.text.includes("```"));
  assert.ok(!("blocks" in m));
});

test("payload の本文メッセージの場所を読む（欠けていれば null）", () => {
  assert.deepEqual(chatDraftMsgRef({ chat_draft_msg: { channel: "C1", ts: "1.2" } }), { channel: "C1", ts: "1.2" });
  assert.equal(chatDraftMsgRef({ chat_draft_msg: { channel: "C1" } }), null);
  assert.equal(chatDraftMsgRef(null), null);
});

test("iMessage/SMS の判定", () => {
  assert.equal(isImessageChannel("iMessage/SMS"), true);
  assert.equal(isImessageChannel("相手から返信（iMessage）"), true);
  assert.equal(isImessageChannel("LINE"), false);
  assert.equal(isImessageChannel("Chatwork・SMSルーム"), false);
});

test("名簿の phones から番号を取り出す（記号を外し、重複・短すぎを除く）", () => {
  assert.deepEqual(phonesFromChatIds({ phones: ["090-1234-5678", "09012345678", "+81 90 1234 5678", "123"] }), [
    "09012345678",
    "+819012345678",
  ]);
  assert.deepEqual(phonesFromChatIds({ phones: "080-0000-1111" }), ["08000001111"]);
  assert.deepEqual(phonesFromChatIds(null), []);
});

test("sms: URL は iOS 形式（&body=）で本文を符号化", () => {
  assert.equal(smsUrl("09012345678", "了解です&よろしく"), "sms:09012345678&body=%E4%BA%86%E8%A7%A3%E3%81%A7%E3%81%99%26%E3%82%88%E3%82%8D%E3%81%97%E3%81%8F");
});

test("案内文: 本文メッセージがあれば「スレッドの案の本文を長押し」、iMessage は開くボタン", () => {
  assert.match(chatDraftHowTo({ channel: "LINE", plainPosted: true }), /スレッドの「案の本文」を長押し/);
  assert.match(chatDraftHowTo({ channel: "Chatwork", appText: "Chatworkで返信", plainPosted: true }), /「Chatworkで返信」/);
  assert.match(chatDraftHowTo({ channel: "iMessage/SMS", sms: true, plainPosted: true }), /「iMessageで開く」/);
  assert.doesNotMatch(chatDraftHowTo({ channel: "LINE", plainPosted: true }), /案を長押し（PC は選択）/);
});

test("sms ページ: 番号は末尾4桁だけ見せ、本文はエスケープ、番号1つなら自動で開く", () => {
  const html = smsPageHtml({ who: "水田塾", draft: "<b>了解</b>", phones: ["09012345678"] });
  assert.ok(html.includes("•••••••5678"));
  assert.ok(!html.includes(">09012345678<"));
  assert.ok(html.includes("&lt;b&gt;了解&lt;/b&gt;"));
  assert.ok(html.includes("location.href"));
  const none = smsPageHtml({ who: "x", draft: "a", phones: [], note: "番号なし" });
  assert.ok(!none.includes("location.href"));
  assert.ok(none.includes("番号なし"));
});

test("［📤 iMessageで送る］は確認ダイアログに相手・番号末尾・文面を出す（番号の全桁は出さない）", () => {
  const b = imsendButton({ id: "t-123456", who: "水田塾", draft: "承知しました。", handle: "+819012345678" });
  assert.equal(b.action_id, MA_IMSEND_ACTION_ID);
  assert.equal(b.value, "ma:imsend:t-123456");
  const c = b.confirm;
  assert.equal(c.confirm.text, "送信する");
  assert.match(c.text.text, /水田塾（•+5678）/);
  assert.match(c.text.text, /承知しました。/);
  assert.ok(!JSON.stringify(b).includes("9012345678"));
  assert.ok(c.text.text.length <= 300);
});

test("送信待ちカードは番号末尾だけ・取りやめの分数を案内", () => {
  const blocks = imsendQueuedBlocks({ who: "水田塾", handle: "+819012345678", draft: "a\nb" });
  const all = JSON.stringify(blocks);
  assert.ok(!all.includes("9012345678"));
  assert.match(all, /送信待ち/);
  assert.match(all, new RegExp(`${IMSEND_EXPIRE_MIN} 分`));
});

test("案内文: 送るボタンがある時は「送信する」で Mac から送る旨", () => {
  assert.match(chatDraftHowTo({ channel: "iMessage/SMS", sms: true, imsend: true, plainPosted: true }), /Mac のメッセージから/);
});
