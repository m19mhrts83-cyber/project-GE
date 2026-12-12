"use client";

import { decideClass } from "@/lib/decideTone";
import { useEffect, useMemo, useState } from "react";
import AllClear from "./AllClear";
import { cleanupItem, LEVEL_LABEL, type Level } from "@/lib/allCore";
import {
  ACTS_UI,
  GROUP_TITLE,
  actLabel,
  groupOf,
  buildCleanupDecisions,
  dueOfWhen,
  initialKeepAction,
  validKeepAction,
  type KeepAction,
  type Choice,
  type Choices,
  type CleanupCard,
  type CleanupSnapshot,
} from "@/lib/cleanupBulk";

type Act = Choice["act"];

function todayIso(): string {
  return new Date(Date.now() + 9 * 3600_000).toISOString().slice(0, 10);
}

/** おすすめを初期の選択にする（外せる）。keep は「残す」を選んだ扱いにはせず未選択のまま。
 *  313 週の整理のカードは本人が選ぶもの（閉じるのは選んだ件だけ）なので初期選択にしない */
function fromSuggest(cards: CleanupCard[]): Choices {
  const out: Choices = {};
  for (const c of cards) if (c.origin !== "313" && c.origin !== "recheck" && (c.suggest === "close" || c.suggest === "drop")) out[c.id] = { act: c.suggest };
  return out;
}

export default function CleanupBulkClient() {
  const [snap, setSnap] = useState<CleanupSnapshot | null>(null);
  const [err, setErr] = useState("");
  const [ch, setCh] = useState<Choices>({});
  const [picked, setPicked] = useState<Record<string, boolean>>({});
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState("");

  useEffect(() => {
    fetch("/api/cleanup", { cache: "no-store" })
      .then((r) => r.json())
      .then((j) => {
        if (!j.ok) throw new Error(j.error || "読み込めませんでした");
        setSnap(j.snapshot);
        if (j.snapshot) setCh(fromSuggest(j.snapshot.cards));
      })
      .catch((e) => setErr(e instanceof Error ? e.message : String(e)));
  }, []);

  // 重要度（期限が近い・優先度が高い→高）の高い順に並べる
  const levels = useMemo(() => {
    const today = todayIso();
    const m: Record<string, Level> = {};
    for (const c of snap?.cards || []) m[c.id] = cleanupItem(c, today).level;
    return m;
  }, [snap]);
  const cards = useMemo(
    () => {
      // グループ（318→313→スター）の順は保ち、その中で重要度の高い順
      const rank = (c: CleanupCard) => ["318", "313", "star"].indexOf(groupOf(c));
      return [...(snap?.cards || [])].sort((a, b) => rank(a) - rank(b) || (levels[b.id] ?? 1) - (levels[a.id] ?? 1));
    },
    [snap, levels],
  );
  const nPicked = useMemo(() => Object.values(picked).filter(Boolean).length, [picked]);
  const counts = useMemo(() => {
    const n: Record<string, number> = { close: 0, drop: 0, reschedule: 0, keep: 0, keep_to_action: 0 };
    for (const c of Object.values(ch)) n[c.act] += 1;
    return n;
  }, [ch]);
  const decided = Object.keys(ch).length;

  function setOne(id: string, v: Choice | null) {
    setCh((p) => {
      const n = { ...p };
      if (v) n[id] = v;
      else delete n[id];
      return n;
    });
  }

  function applyToPicked(act: Act) {
    setCh((p) => {
      const n = { ...p };
      for (const [id, on] of Object.entries(picked)) if (on) n[id] = { act };
      return n;
    });
    setPicked({});
  }

  async function submit() {
    if (!snap) return;
    const rows = buildCleanupDecisions(cards, ch, Date.now().toString(36), new Date().toISOString());
    if (!rows.length) return setMsg("選んだものがありません");
    setSaving(true);
    setMsg("");
    try {
      const r = await fetch("/api/cleanup", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ decisions: rows }) });
      const j = await r.json().catch(() => ({}));
      const savedIds: string[] = Array.isArray(j.savedIds) ? j.savedIds : [];
      if (!savedIds.length) throw new Error(`保存できませんでした（${j.error || r.status}）。選んだ内容はそのまま残しています。もう一度「確定する」を押してください`);
      // 保存できた件だけ画面から外す。保存できなかった件は選択も残して、失敗と分かるようにする
      const done = new Set(savedIds);
      setSnap({ ...snap, cards: cards.filter((c) => !done.has(c.id)) });
      setCh((p) => Object.fromEntries(Object.entries(p).filter(([id]) => !done.has(id))));
      const nFail = rows.length - savedIds.length;
      setMsg(
        nFail > 0
          ? `⚠ ${savedIds.length} 件を記録、${nFail} 件は記録できませんでした（選択は残してあります。もう一度「確定する」を押してください）`
          : `${savedIds.length} 件を記録しました。30分以内に Todoist へ反映されます（やる事へ回した分は「やる事」タブにすぐ出ます）`,
      );
    } catch (e) {
      setMsg(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  }

  if (err) return <p className="meta">{err}</p>;
  if (!snap) return <p className="meta">読み込み中…</p>;
  if (!cards.length)
    return (
      <div>
        {msg && <div className="wk-banner ok"><span>{msg}</span></div>}
        <AllClear title="今、片付けるものはありません" sub="ぜんぶ終わったよ、おめでとう！🎉" />
        <p className="meta">材料は 30 分ごとに更新されます（スター付きメール由来・318の判断依頼）。</p>
      </div>
    );

  return (
    <div className="wk-section bulk">
      <div className="glass wk-head">
        <div>
          <div className="meta">
            {[
              snap.from_318 ? `318の判断依頼 ${snap.from_318} 件` : "",
              snap.from_313 ? `313 週の整理 ${snap.from_313} 件` : "",
              `スター付きメール由来 ${snap.total - (snap.from_318 || 0) - (snap.from_313 || 0)} 件`,
            ].filter(Boolean).join("＋")}
          </div>
          <div className="wk-progress">
            <b>{decided}</b>
            <span>件を選んだ（完了 {counts.close}／やめる {counts.drop}／やる事へ {counts.keep_to_action}／残す {counts.keep}）</span>
          </div>
        </div>
        <button className="primary bulk-submit" disabled={saving || !decided} onClick={submit}>
          {saving ? "保存中…" : "確定する"}
        </button>
      </div>
      {!!snap.ai_stuck && (
        <div className="meta" style={{ margin: "0 4px" }}>🤖 AI 側で止まっている物 {snap.ai_stuck} 件（ここには出しません）</div>
      )}
      {msg && (
        <div
          className={`wk-banner ${/^(⚠|保存できません)/.test(msg) ? "" : "ok"}`}
          style={/^(⚠|保存できません)/.test(msg) ? { borderColor: "var(--negative, #e5484d)", color: "var(--negative, #e5484d)" } : undefined}
        >
          <span>{msg}</span>
        </div>
      )}

      <div className="glass wk-card">
        <div className="meta">チェックしたものを まとめて（{nPicked} 件）</div>
        <div className="btn-row">
          <button disabled={!nPicked} onClick={() => applyToPicked("close")}>完了</button>
          <button disabled={!nPicked} onClick={() => applyToPicked("drop")}>やめる</button>
        </div>
        <button className="wk-link" onClick={() => setPicked(Object.fromEntries(cards.map((c) => [c.id, true])))}>全部チェック</button>
        <button className="wk-link" onClick={() => setPicked({})}>チェックを外す</button>
      </div>

      {cards.map((c, i) => {
        const v = ch[c.id];
        const g = groupOf(c);
        const head = i === 0 || groupOf(cards[i - 1]) !== g;
        const acts = ACTS_UI;
        return (
          <div key={c.id}>
          {head && <div className="eyebrow acc" style={{ margin: "12px 4px 4px" }}>{GROUP_TITLE[g]}</div>}
          <div className="glass wk-card">
            <label style={{ display: "flex", gap: 8, alignItems: "flex-start" }}>
              <input type="checkbox" checked={!!picked[c.id]} onChange={(e) => setPicked((p) => ({ ...p, [c.id]: e.target.checked }))} />
              <span style={{ flex: 1 }}>
                <b>
                  {levels[c.id] === 3 && <span className="seg-badge" style={{ marginRight: 6 }}>{LEVEL_LABEL[3]}</span>}
                  {c.title}
                </b>
                <span className="meta" style={{ display: "block" }}>
                  {[
                    c.origin === "318" && "318 判断依頼",
                    c.origin === "313" && "313 週の整理",
                    c.origin === "recheck" && "決め直し",
                    c.sender,
                    c.mail_date && `${c.mail_date}のメール`,
                    c.age_days != null && `${c.age_days}日前`,
                    (c.deadline || (c.origin === "318" && c.due)) && `期限 ${c.deadline || c.due}`,
                    c.prev,
                  ].filter(Boolean).join("｜")}
                </span>
              </span>
            </label>
            {c.summary && <div className="meta">{c.summary}</div>}
            <div className="meta">
              {c.origin === "313" || c.origin === "recheck" ? `${c.why}（やめるも完了扱い・削除はしません）` : `おすすめ: ${c.suggest === "keep" ? "残す→やる事へ" : actLabel(c, c.suggest)}（${c.why}）`}
            </div>
            <div className="btn-row">
              {acts.map((a) => (
                <button
                  key={a}
                  className={`${decideClass(a)} ${v?.act === a ? "primary" : ""}`}
                  onClick={() => setOne(c.id, v?.act === a ? null : a === "keep_to_action" ? { act: a, todo: initialKeepAction(c, todayIso()) } : { act: a })}
                >
                  {actLabel(c, a)}
                </button>
              ))}
              {c.evidence_url && (
                <a className="wk-link" href={c.evidence_url} target="_blank" rel="noreferrer">根拠を開く</a>
              )}
              {c.gmail_url && (
                <a className="wk-link" href={c.gmail_url} target="_blank" rel="noreferrer">メールを開く</a>
              )}
            </div>
            {v?.act === "keep_to_action" && v.todo && (
              <KeepPanel todo={v.todo} onChange={(todo) => setOne(c.id, { act: "keep_to_action", todo })} />
            )}
          </div>
          </div>
        );
      })}

      <div className="glass bulk-foot">
        <div className="meta">{decided} 件を選んだ（完了 {counts.close}／やめる {counts.drop}／やる事へ {counts.keep_to_action}／残す {counts.keep}）</div>
        <button className="primary bulk-submit" disabled={saving || !decided} onClick={submit}>
          {saving ? "保存中…" : `確定する（${decided} 件）`}
        </button>
      </div>
    </div>
  );
}

/** 残す→やる事へ の小さな欄。AI案が入っていて、直さずに確定できる（直すとその場で反映） */
function KeepPanel({ todo, onChange }: { todo: KeepAction; onChange: (t: KeepAction) => void }) {
  const set = (p: Partial<KeepAction>) => {
    const n = { ...todo, ...p };
    if (p.when && p.when !== "date") n.due = dueOfWhen(p.when, todayIso());
    onChange(n);
  };
  return (
    <div className="keep-panel" style={{ display: "flex", flexDirection: "column", gap: 8, padding: "8px 0 0" }}>
      <label className="meta" style={{ display: "flex", flexDirection: "column", gap: 4 }}>
        次の一手（1行・AI案を入れてあります）
        <input type="text" value={todo.next} maxLength={120} onChange={(e) => set({ next: e.target.value })} aria-label="次の一手" />
      </label>
      <div className="btn-row" role="group" aria-label="誰が">
        <button className={todo.who === "self" ? "primary" : ""} onClick={() => set({ who: "self" })}>自分</button>
        <button className={todo.who === "ai" ? "primary" : ""} onClick={() => set({ who: "ai" })}>AI・ボット</button>
      </div>
      <div className="btn-row" role="group" aria-label="いつ">
        <button className={todo.when === "today" ? "primary" : ""} onClick={() => set({ when: "today" })}>今日</button>
        <button className={todo.when === "week" ? "primary" : ""} onClick={() => set({ when: "week" })}>今週</button>
        <button className={todo.when === "date" ? "primary" : ""} onClick={() => set({ when: "date" })}>日付</button>
        {todo.when === "date" && (
          <input type="date" value={todo.due} onChange={(e) => set({ due: e.target.value })} aria-label="日付" />
        )}
      </div>
      <div className="meta">
        {validKeepAction(todo) ? `→ やる事（${todo.who === "ai" ? "AI・ボット" : "自分"}・${todo.due}まで）に移ります` : "次の一手と日付を入れてください（空のままだと記録されません）"}
      </div>
    </div>
  );
}
