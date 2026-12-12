"use client";

import { useEffect, useMemo, useState } from "react";
import AllClear from "./AllClear";
import { BUCKET_TITLE, addDaysIso, buildActionDecisions, groupActions, isDate, type ActionItem, type Bucket, type CleanupSnapshot } from "@/lib/cleanupBulk";

function todayIso(): string {
  return new Date(Date.now() + 9 * 3600_000).toISOString().slice(0, 10);
}

/** 313 やる事タブ。ラベル「やる事」の物を 今日／今週／それ以降 で並べる。済んだ／日を変える だけ */
export default function ActionsClient() {
  const [items, setItems] = useState<ActionItem[] | null>(null);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState("");
  const [moving, setMoving] = useState<{ id: string; due: string } | null>(null);

  useEffect(() => {
    fetch("/api/cleanup", { cache: "no-store" })
      .then((r) => r.json())
      .then((j) => {
        if (!j.ok) throw new Error(j.error || "読み込めませんでした");
        setItems(((j.snapshot as CleanupSnapshot | null)?.actions) || []);
      })
      .catch((e) => setErr(e instanceof Error ? e.message : String(e)));
  }, []);

  const today = todayIso();
  const groups = useMemo(() => groupActions(items || [], today), [items, today]);

  async function send(it: ActionItem, act: "close" | "reschedule", due?: string) {
    const rows = buildActionDecisions(it, act, due, Date.now().toString(36), new Date().toISOString());
    if (!rows.length) return setMsg("日付を選んでください");
    setBusy(it.id);
    setMsg("");
    try {
      const r = await fetch("/api/cleanup", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ decisions: rows }) });
      const j = await r.json().catch(() => ({}));
      if (!Array.isArray(j.savedIds) || !j.savedIds.length) throw new Error(`保存できませんでした（${j.error || r.status}）。もう一度押してください`);
      setItems((p) => (p || []).flatMap((x) => (x.id !== it.id ? [x] : act === "close" ? [] : [{ ...x, due: due! }])));
      setMoving(null);
      setMsg(act === "close" ? "済みにしました。30分以内に Todoist へ反映されます" : `${due} に変えました。30分以内に Todoist へ反映されます`);
    } catch (e) {
      setMsg(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy("");
    }
  }

  if (err) return <p className="meta">{err}</p>;
  if (!items) return <p className="meta">読み込み中…</p>;
  if (!items.length)
    return (
      <div>
        {msg && <div className="wk-banner ok"><span>{msg}</span></div>}
        <AllClear title="やる事はありません" sub="「判断」で「残す→やる事へ」を選ぶと、ここに並びます" />
      </div>
    );

  return (
    <div className="wk-section bulk">
      {msg && (
        <div className={`wk-banner ${/^保存できません/.test(msg) ? "" : "ok"}`}><span>{msg}</span></div>
      )}
      {(["today", "week", "later"] as Bucket[]).map((b) =>
        groups[b].length ? (
          <div key={b}>
            <div className="eyebrow acc" style={{ margin: "12px 4px 4px" }}>{BUCKET_TITLE[b]}（{groups[b].length}）</div>
            {groups[b].map((it) => (
              <div key={it.id} className="glass wk-card">
                <b>{it.title}</b>
                <div className="meta">
                  次の一手: {it.next_step || "（未設定）"}
                  {"｜"}
                  {it.who === "ai" ? "🤖 AI・ボット" : "自分"}
                  {it.due ? `｜期日 ${it.due}${it.due < today ? "（過ぎている）" : ""}` : "｜期日なし"}
                </div>
                <div className="btn-row">
                  <button className="d-take" disabled={busy === it.id} onClick={() => send(it, "close")}>済んだ</button>
                  <button
                    className="d-hold"
                    disabled={busy === it.id}
                    onClick={() => setMoving(moving?.id === it.id ? null : { id: it.id, due: addDaysIso(today, 1) })}
                  >
                    日を変える
                  </button>
                  {it.gmail_url && <a className="wk-link" href={it.gmail_url} target="_blank" rel="noreferrer">メールを開く</a>}
                </div>
                {moving?.id === it.id && (
                  <div className="btn-row">
                    <button onClick={() => setMoving({ id: it.id, due: addDaysIso(today, 1) })}>明日</button>
                    <button onClick={() => setMoving({ id: it.id, due: addDaysIso(today, 7) })}>1週間後</button>
                    <input type="date" value={moving.due} onChange={(e) => setMoving({ id: it.id, due: e.target.value })} aria-label="新しい日" />
                    <button className="primary" disabled={!isDate(moving.due) || busy === it.id} onClick={() => send(it, "reschedule", moving.due)}>
                      {moving.due} にする
                    </button>
                  </div>
                )}
              </div>
            ))}
          </div>
        ) : null,
      )}
    </div>
  );
}
