import { test } from "node:test";
import assert from "node:assert/strict";
import {
  buildCleanupDecisions, addDaysIso, actLabel, groupOf, buildActionDecisions, bucketOf, groupActions, dueOfWhen, endOfWeek,
  windowDays, defaultNextStep, initialKeepAction, mergeActions, pendingLast, type CleanupCard, type DecisionRow,
} from "../lib/cleanupBulk.ts";
import { normalizeDecision } from "../lib/decisionContract.ts";

const card = (id: string, suggest: CleanupCard["suggest"] = "keep"): CleanupCard => ({
  id, title: `タスク${id}`, sender: "S", subject: "", mail_date: "2026-07-10", summary: "", gmail_url: "", due: null,
  added_at: "2026-11-16", age_days: 130, suggest, why: "理由",
});

test("選んだものだけ記録し、keep は defer になる", () => {
  const rows = buildCleanupDecisions(
    [card("a", "close"), card("b"), card("c"), card("d")],
    { a: { act: "close" }, b: { act: "keep" }, c: { act: "reschedule", due: "2026-11-24" } },
    "n1",
    "2026-11-17T00:00:00Z",
  );
  assert.deepEqual(rows.map((r) => r.action), ["close", "defer", "reschedule"]);
  assert.equal((rows[2].payload as { due: string }).due, "2026-11-24");
  assert.equal((rows[0].payload as { followed_suggest: boolean }).followed_suggest, true);
  for (const r of rows) assert.ok(normalizeDecision(r).ok);
});

test("日付のない reschedule は記録しない", () => {
  assert.equal(buildCleanupDecisions([card("a")], { a: { act: "reschedule" } }, "n", "2026-11-17T00:00:00Z").length, 0);
});

test("318 の判断依頼は印付きで記録し、契約を通る", () => {
  const c318: CleanupCard = { ...card("x"), origin: "318", due: "2026-11-20", prev: "前回: 残す（2026-11-01）" };
  const rows = buildCleanupDecisions([c318, card("y")], { x: { act: "keep" }, y: { act: "close" } }, "n", "2026-11-23T00:00:00Z");
  const p = rows[0].payload as { label: string; origin?: string; bulk: boolean };
  assert.equal(p.label, "318判断依頼");
  assert.equal(p.origin, "318");
  assert.equal(p.bulk, true);
  assert.equal(rows[0].surface, "todoist_313");
  assert.equal((rows[1].payload as { label: string }).label, "スター起票");
  for (const r of rows) assert.ok(normalizeDecision(r).ok);
});

test("313 週の整理: 済み・やめる・残すだけ記録し、印と呼び方が付く", () => {
  const c = (id: string): CleanupCard => ({ ...card(id, "drop"), origin: "313", why: "30日 動きなし・期日なし" });
  const rows = buildCleanupDecisions(
    [c("p"), c("q"), c("r"), c("s")],
    { p: { act: "close" }, q: { act: "drop" }, r: { act: "keep" }, s: { act: "reschedule", due: "2026-12-01" } },
    "n",
    "2026-11-27T11:00:00Z",
  );
  assert.deepEqual(rows.map((r) => r.action), ["close", "drop", "defer"]); // 日を変えるは 313 では記録しない
  for (const r of rows) {
    const p = r.payload as { origin?: string; label: string };
    assert.equal(p.origin, "313");
    assert.equal(p.label, "313週の整理");
    assert.ok(normalizeDecision(r).ok);
  }
  assert.equal(actLabel(c("p"), "drop"), "やめる");
  assert.equal(actLabel(card("z"), "drop"), "やめる"); // 画面の呼び方は全部同じ（削除はしない）
  assert.equal(groupOf(c("p")), "313");
  assert.equal(groupOf(card("z")), "star");
});

test("addDaysIso", () => assert.equal(addDaysIso("2026-11-17", 7), "2026-11-24"));

// ---- 判断とやる事を分ける ----

const todo = { next: "返信する", who: "ai" as const, when: "week" as const, due: "2026-12-13" };

test("残す→やる事へ: keep_to_action で次の一手・誰・いつを payload に記録し、契約を通る", () => {
  const rows = buildCleanupDecisions([card("a")], { a: { act: "keep_to_action", todo } }, "n", "2026-12-12T01:00:00Z");
  assert.equal(rows.length, 1);
  assert.equal(rows[0].action, "keep_to_action");
  const p = rows[0].payload as Record<string, unknown>;
  assert.equal(p.next_step, "返信する");
  assert.equal(p.who, "ai");
  assert.equal(p.when, "week");
  assert.equal(p.due, "2026-12-13");
  assert.equal(p.window_days, 1);
  assert.ok(normalizeDecision(rows[0]).ok);
});

test("次の一手が空・期日が日付でない keep_to_action は記録しない", () => {
  const at = "2026-12-12T01:00:00Z";
  assert.equal(buildCleanupDecisions([card("a")], { a: { act: "keep_to_action", todo: { ...todo, next: "  " } } }, "n", at).length, 0);
  assert.equal(buildCleanupDecisions([card("a")], { a: { act: "keep_to_action", todo: { ...todo, due: "x" } } }, "n", at).length, 0);
  assert.equal(buildCleanupDecisions([card("a")], { a: { act: "keep_to_action" } }, "n", at).length, 0);
});

test("やめる（drop）は削除しない印 close_only が付く", () => {
  const rows = buildCleanupDecisions([card("a")], { a: { act: "drop" } }, "n", "2026-12-12T01:00:00Z");
  assert.equal((rows[0].payload as { close_only?: boolean }).close_only, true);
});

test("決め直しカード（recheck）も同じ3つで記録できる", () => {
  const c: CleanupCard = { ...card("r"), origin: "recheck" };
  assert.equal(groupOf(c), "recheck");
  const rows = buildCleanupDecisions([c], { r: { act: "keep_to_action", todo } }, "n", "2026-12-12T01:00:00Z");
  assert.equal((rows[0].payload as { label: string }).label, "やる事の決め直し");
  assert.ok(normalizeDecision(rows[0]).ok);
});

test("いつ→期日: 今日／今週（日曜まで）／日付", () => {
  assert.equal(endOfWeek("2026-12-12"), "2026-12-13"); // 土曜 → 翌日の日曜
  assert.equal(endOfWeek("2026-12-13"), "2026-12-13"); // 日曜はその日
  assert.equal(endOfWeek("2026-12-14"), "2026-12-20"); // 月曜
  assert.equal(dueOfWhen("today", "2026-12-12"), "2026-12-12");
  assert.equal(dueOfWhen("week", "2026-12-12"), "2026-12-13");
  assert.equal(dueOfWhen("date", "2026-12-12", "2026-12-25"), "2026-12-25");
  assert.equal(dueOfWhen("date", "2026-12-12", "bad"), "2026-12-13");
  assert.equal(windowDays("2026-12-12", "2026-12-12"), 1);
  assert.equal(windowDays("2026-12-18", "2026-12-12"), 6);
  assert.equal(windowDays("2027-03-01", "2026-12-12"), 7);
});

test("次の一手の案は初期値で、そのまま確定できる", () => {
  const c = card("a");
  const k = initialKeepAction({ ...c, title: "着金を確認", summary: "入金されたか" }, "2026-12-12");
  assert.ok(k.next.length > 0);
  assert.equal(k.who, "self");
  assert.equal(k.due, "2026-12-13");
  assert.equal(defaultNextStep({ ...c, next_step: " 電話する " }), "電話する");
  const rows = buildCleanupDecisions([c], { a: { act: "keep_to_action", todo: initialKeepAction(c, "2026-12-12") } }, "n", "2026-12-12T01:00:00Z");
  assert.equal(rows.length, 1); // 直さずに記録できる
});

test("やる事タブ: 今日／今週／それ以降に並べる", () => {
  const t = "2026-12-12"; // 土曜
  assert.equal(bucketOf("2026-12-10", t), "today"); // 超過も今日
  assert.equal(bucketOf("2026-12-12", t), "today");
  assert.equal(bucketOf("2026-12-13", t), "week");
  assert.equal(bucketOf("2026-12-14", t), "later");
  assert.equal(bucketOf(null, t), "later");
  const g = groupActions(
    ["2026-12-20", "2026-12-12", "2026-12-13"].map((due, i) => ({ id: `i${i}`, title: "t", next_step: "n", who: "self" as const, due })),
    t,
  );
  assert.deepEqual([g.today.length, g.week.length, g.later.length], [1, 1, 1]);
});

test("やる事の 済んだ／日を変える は完了・日変更で記録（削除なし）", () => {
  const it = { id: "x", title: "t", next_step: "n" };
  const done = buildActionDecisions(it, "close", undefined, "n", "2026-12-12T01:00:00Z");
  assert.equal(done[0].action, "close");
  assert.equal((done[0].payload as { origin: string }).origin, "action");
  assert.ok(normalizeDecision(done[0]).ok);
  const mv = buildActionDecisions(it, "reschedule", "2026-12-15", "n", "2026-12-12T01:00:00Z");
  assert.equal(mv[0].action, "reschedule");
  assert.equal((mv[0].payload as { due: string }).due, "2026-12-15");
  assert.ok(normalizeDecision(mv[0]).ok);
  assert.equal(buildActionDecisions(it, "reschedule", undefined, "n", "2026-12-12T01:00:00Z").length, 0);
});

test("反映待ちの判断を重ねる: 決めたカードは戻らず、やる事にすぐ出る・済んだは消える", () => {
  const row = (id: number, action: string, target_id: string, payload: Record<string, unknown> = {}): DecisionRow => ({ id, action, target_id, subject: `t${target_id}`, payload: { bulk: true, ...payload } });
  const rows = [
    row(1, "keep_to_action", "a", { due: "2026-12-13", next_step: "返信", who: "ai" }),
    row(2, "keep_to_action", "b", { due: "2026-12-13", next_step: "電話" }),
    row(3, "close", "b", { origin: "action" }), // b は済んだ
    row(4, "reschedule", "c", { due: "2026-12-20", origin: "action" }),
    row(5, "keep_to_action", "d", { due: "2026-12-13", next_step: "済み反映" }),
  ];
  const done = new Set(["5"]); // d は反映済み（Todoist 側から materials に載る）
  const pend = pendingLast(rows, done);
  assert.deepEqual([...pend.keys()].sort(), ["a", "b", "c"]);
  const base = [{ id: "c", title: "tc", next_step: "x", who: "self" as const, due: "2026-12-14" }];
  const out = mergeActions(base, rows, done);
  const by = Object.fromEntries(out.map((x) => [x.id, x]));
  assert.equal(by.a.who, "ai");
  assert.equal(by.a.next_step, "返信");
  assert.equal(by.b, undefined);
  assert.equal(by.c.due, "2026-12-20");
  assert.equal(by.d, undefined);
});
