import { test } from "node:test";
import assert from "node:assert/strict";
import { CALL_ONLY, readableSlack, slackTitle, topicHeadline } from "../lib/slackText.ts";

// すべて架空の文
const CHIEF = "<@U0CLH5AARJT>";
const topic = (body: string) => `[Slack #sample-room 1/2 09:30・依頼] ${body}\n既存：近いタスクなし。`;

test("先頭の呼びかけは外して本文から始める", () => {
  assert.equal(slackTitle(`${CHIEF} 棚の並びを直してください`), "棚の並びを直してください");
  assert.equal(topicHeadline(topic(`${CHIEF}、棚の並びを直してください`), 80), "棚の並びを直してください");
  assert.equal(topicHeadline(topic(`${CHIEF}\n棚の並びを直して`), 80), "棚の並びを直して");
});

test("途中の呼びかけは名前にする。知らない ID は @メンバー", () => {
  assert.equal(readableSlack(`あとで ${CHIEF} に聞く`), "あとで @シャア大佐 に聞く");
  assert.equal(readableSlack("<@U0ZZZZZZZZ> と <@U0ZZZZZZZZ|sample>"), "@メンバー と @メンバー");
});

test("呼びかけが複数並んでも先頭はまとめて外す", () => {
  const four = `${CHIEF} <@U0CL28WBAA2> <@U0CKVN9L2BC> <!here>`;
  assert.equal(slackTitle(`${four} 掃除の当番`), "掃除の当番");
  assert.equal(readableSlack(four), "@シャア大佐 @こんぶ隊長 @ラス隊長 @here");
});

test("呼びかけだけの物は、チャンネルと日時で見分ける", () => {
  assert.equal(slackTitle(`${CHIEF} <@U0CL28WBAA2>`), CALL_ONLY);
  assert.equal(topicHeadline(topic(CHIEF), 14), `${CALL_ONLY}#sample-room 1/2 09:30`);
  assert.equal(topicHeadline(CHIEF, 14), CALL_ONLY);
});

test("リンク・チャンネル・全体呼びかけ・記号", () => {
  assert.equal(readableSlack("<https://example.com/a|手順書>と<https://example.com/b>"), "手順書とhttps://example.com/b");
  assert.equal(readableSlack("<#C0SAMPLE|sample-room> と <#C0SAMPLE>"), "#sample-room と #チャンネル");
  assert.equal(readableSlack("<!channel> A &amp; B &lt;C&gt; &amp;lt;"), "@channel A & B <C> &lt;");
});

test("途中で切れた呼びかけは出さない", () => {
  assert.equal(readableSlack("登録対象：「確認を <@U0CL…」"), "登録対象：「確認を …」");
  assert.equal(slackTitle("<@U0CLH5A"), CALL_ONLY);
});

test("ふつうの文は変わらない。空文字は空", () => {
  const plain = "見積の下書きを 1/10 までに作る (a < b)";
  assert.equal(readableSlack(plain), plain);
  assert.equal(slackTitle(plain), plain);
  assert.equal(slackTitle(""), "");
  assert.equal(readableSlack(""), "");
});

test("切り詰めは呼びかけを外した後の文に対して行う", () => {
  assert.equal(topicHeadline(topic(`${CHIEF} あいうえおかきくけこさしすせそ`), 14), "あいうえおかきくけこさしすせ…");
  assert.equal(topicHeadline(topic("todoistへ追加して。棚の整理"), 14), "棚の整理");
});
