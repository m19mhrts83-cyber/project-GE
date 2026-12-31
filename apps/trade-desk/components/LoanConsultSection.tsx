"use client";

import { useCallback, useEffect, useState } from "react";
import { todayJst } from "@/lib/reDealStages";
import {
  LOAN_CHANNELS,
  LOAN_PURPOSES,
  LOAN_SCHEMES,
  LOAN_SCHEME_LABEL,
  LOAN_STATUSES,
  OFFERED_TERM_FIELDS,
  isNextActionOverdue,
  type LoanConsult,
} from "@/lib/reLoanConsults";

type Lender = { id: string; name: string; display_name?: string | null };
type Form = Record<string, string>;

const input: React.CSSProperties = {
  fontSize: 13,
  padding: "4px 6px",
  border: "1px solid var(--line)",
  borderRadius: 4,
  width: "100%",
  boxSizing: "border-box",
};
const smallBtn: React.CSSProperties = { fontSize: 12, padding: "4px 8px" };
const grid: React.CSSProperties = {
  display: "grid",
  gridTemplateColumns: "repeat(auto-fill, minmax(140px, 1fr))",
  gap: 6,
  marginTop: 6,
};

const MAN = 10000;
const AMOUNTS = ["ask_amount_jpy", "offered_amount_jpy"];
const PLAIN = [
  "lender_id",
  "lender_branch",
  "consulted_on",
  "channel",
  "via_person",
  "ask_term_months",
  "ask_rate_pct",
  "ask_notes",
  "response_on",
  "offered_term_months",
  "offered_rate_pct",
  "reason",
  "next_action",
  "next_action_due",
  "decision_id",
  "source_ref",
] as const;

function toForm(c: LoanConsult | null, forLoan: boolean): Form {
  const f: Form = {
    scheme: c?.scheme || (forLoan ? "refinance" : "other"),
    purpose: c?.purpose || (forLoan ? "借換え" : "購入"),
    status: c?.status || "打診中",
  };
  for (const k of PLAIN) f[k] = c?.[k] != null ? String(c[k]) : "";
  if (!c) f.consulted_on = todayJst();
  for (const k of AMOUNTS) {
    const v = c?.[k as "ask_amount_jpy"];
    f[k] = v != null ? String(Number(v) / MAN) : "";
  }
  for (const [k] of OFFERED_TERM_FIELDS) f[`term_${k}`] = c?.offered_terms_json?.[k] || "";
  return f;
}

function toBody(f: Form, c: LoanConsult | null) {
  const body: Record<string, unknown> = {
    scheme: f.scheme,
    purpose: f.purpose,
    status: f.status,
  };
  for (const k of PLAIN) body[k] = f[k];
  for (const k of AMOUNTS) body[k] = f[k] === "" ? "" : Math.round(Number(f[k]) * MAN);
  const terms: Record<string, string> = { ...(c?.offered_terms_json || {}) };
  for (const [k] of OFFERED_TERM_FIELDS) terms[k] = f[`term_${k}`];
  body.offered_terms_json = terms;
  return body;
}

const man = (v: number | null) => (v != null ? `${(Number(v) / MAN).toLocaleString()}万円` : null);

function offeredText(c: LoanConsult) {
  const parts = [
    man(c.offered_amount_jpy),
    c.offered_term_months != null ? `${c.offered_term_months}ヶ月` : null,
    c.offered_rate_pct != null ? `${c.offered_rate_pct}%` : null,
  ].filter(Boolean);
  return parts.length ? parts.join(" / ") : "—";
}

/** 案件（dealId）か借入（loanId）のどちらかの打診を扱う */
type Props = { dealId: string; loanId?: never } | { loanId: string; dealId?: never };

export default function LoanConsultSection({ dealId, loanId }: Props) {
  const url = loanId
    ? `/api/re/loans/${encodeURIComponent(loanId)}/loan-consults`
    : `/api/re/deals/${dealId}/loan-consults`;
  const [consults, setConsults] = useState<LoanConsult[] | null>(null);
  const [lenders, setLenders] = useState<Lender[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  /** "new" = 追加、id = 編集 */
  const [editing, setEditing] = useState<string | null>(null);
  const [form, setForm] = useState<Form>({});
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);

  const load = useCallback(async (): Promise<LoanConsult[] | null> => {
    try {
      const res = await fetch(url, { cache: "no-store" });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
      setConsults(data.consults);
      setLenders(data.lenders || []);
      setLoadError(null);
      return data.consults;
    } catch (e) {
      setLoadError(e instanceof Error ? e.message : "エラー");
      return null;
    }
  }, [url]);

  useEffect(() => {
    setConsults(null);
    setEditing(null);
    setMsg(null);
    void load();
  }, [load]);

  const current = consults?.find((c) => c.id === editing) || null;

  function open(c: LoanConsult | null) {
    setEditing(c ? c.id : "new");
    setForm(toForm(c, Boolean(loanId)));
    setMsg(null);
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setMsg(null);
    try {
      const body = toBody(form, current);
      const res = await fetch(url, {
        method: current ? "PATCH" : "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(current ? { ...body, consult_id: current.id } : body),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        setMsg(data.error || "保存に失敗しました");
        return;
      }
      setEditing(null);
      // 保存の成功と、一覧への反映は別々に確かめる
      const saved = data.consult as LoanConsult;
      const rows = await load();
      setMsg(
        rows?.some((r) => r.id === saved.id && r.updated_at === saved.updated_at)
          ? "保存し、一覧への反映を確認しました"
          : "保存はできましたが、一覧への反映を確認できません。再読込してください"
      );
    } catch (err) {
      setMsg(err instanceof Error ? err.message : "エラー");
    } finally {
      setBusy(false);
    }
  }

  const lenderName = (id: string | null) => {
    const l = lenders.find((x) => x.id === id);
    return l ? l.display_name || l.name : id || "未選択";
  };

  const field = (key: string, label: string, type = "text", step?: string) => (
    <label className="meta">
      {label}
      <input
        type={type}
        step={step}
        min={type === "number" ? 0 : undefined}
        style={input}
        value={form[key] || ""}
        onChange={(e) => setForm({ ...form, [key]: e.target.value })}
      />
    </label>
  );
  const select = (key: string, label: string, options: [string, string][]) => (
    <label className="meta">
      {label}
      <select
        style={input}
        value={form[key] || ""}
        onChange={(e) => setForm({ ...form, [key]: e.target.value })}
      >
        {options.map(([v, l]) => (
          <option key={v} value={v}>
            {l}
          </option>
        ))}
      </select>
    </label>
  );
  const same = (xs: readonly string[]): [string, string][] => xs.map((x) => [x, x]);
  const today = todayJst();

  return (
    <div style={{ marginTop: 12, borderTop: "1px solid var(--ok-line)", paddingTop: 8, fontSize: 12 }}>
      <div style={{ fontWeight: 600 }}>融資の打診・調整（記録のみ。送信はしない）</div>
      {loadError ? (
        <div style={{ color: "var(--high)", marginTop: 4 }}>
          打診の記録を読み込めません（記録なしとは限りません）: {loadError}{" "}
          <button type="button" className="btn" style={smallBtn} onClick={() => void load()}>
            再読込
          </button>
        </div>
      ) : consults == null ? (
        <div className="meta">読み込み中…</div>
      ) : consults.length === 0 ? (
        <div className="meta">まだ記録がありません</div>
      ) : (
        <div style={{ overflowX: "auto" }}>
          <table style={{ width: "100%", borderCollapse: "collapse", marginTop: 4 }}>
            <thead>
              <tr style={{ textAlign: "left" }}>
                {["金融機関", "打診日", "状態", "提示条件", "次の一手と期限", ""].map((h) => (
                  <th key={h} style={{ padding: "2px 4px" }}>
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {consults.map((c) => {
                const overdue = isNextActionOverdue(c, today);
                const cell: React.CSSProperties = {
                  padding: "4px",
                  borderTop: "1px solid var(--ok-line)",
                  verticalAlign: "top",
                };
                return (
                  <tr key={c.id}>
                    <td style={cell}>
                      {lenderName(c.lender_id)}
                      {c.lender_branch ? ` ${c.lender_branch}` : ""}
                    </td>
                    <td style={cell}>{c.consulted_on || "—"}</td>
                    <td style={cell}>{c.status}</td>
                    <td style={cell}>
                      {offeredText(c)}
                      {c.reason ? <div className="meta">理由: {c.reason}</div> : null}
                    </td>
                    <td
                      style={{
                        ...cell,
                        ...(overdue
                          ? { background: "var(--bad-soft)", color: "var(--high)", fontWeight: 700 }
                          : {}),
                      }}
                    >
                      {overdue ? "⚠ 期限切れ " : ""}
                      {c.next_action || "—"}
                      {c.next_action_due ? `（${c.next_action_due}）` : ""}
                    </td>
                    <td style={cell}>
                      <button type="button" className="btn" style={smallBtn} onClick={() => open(c)}>
                        編集
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {editing ? (
        <form onSubmit={submit}>
          <div style={{ fontWeight: 600, marginTop: 8 }}>{current ? "打診を編集" : "打診を追加"}</div>
          <div style={grid}>
            {select("lender_id", "金融機関", [
              ["", "未選択"],
              ...lenders.map((l): [string, string] => [l.id, l.display_name || l.name]),
            ])}
            {field("lender_branch", "支店")}
            {select("scheme", "スキーム", LOAN_SCHEMES.map((s) => [s, LOAN_SCHEME_LABEL[s]]))}
            {select("purpose", "目的", same(LOAN_PURPOSES))}
            {field("consulted_on", "打診日", "date")}
            {select("channel", "経路", [["", "—"], ...same(LOAN_CHANNELS)])}
            {field("via_person", "紹介者・窓口")}
            {select("status", "状態", same(LOAN_STATUSES))}
          </div>
          <div style={grid}>
            {field("ask_amount_jpy", "希望額（万円）", "number", "any")}
            {field("ask_term_months", "希望期間（月）", "number", "1")}
            {field("ask_rate_pct", "希望金利（%）", "number", "any")}
            {field("ask_notes", "希望の補足")}
          </div>
          <div style={grid}>
            {field("response_on", "回答日", "date")}
            {field("offered_amount_jpy", "提示額（万円）", "number", "any")}
            {field("offered_term_months", "提示期間（月）", "number", "1")}
            {field("offered_rate_pct", "提示金利（%）", "number", "any")}
            {OFFERED_TERM_FIELDS.map(([k, label]) => (
              <span key={k}>{field(`term_${k}`, label)}</span>
            ))}
            {field("reason", "否決・減額の理由（相手の言葉のまま）")}
          </div>
          <div style={grid}>
            {field("next_action", "次の一手")}
            {field("next_action_due", "期限", "date")}
            {field("decision_id", "判断ログID")}
            {field("source_ref", "出所（場所だけ。本文は入れない）")}
          </div>
          <div style={{ display: "flex", gap: 4, marginTop: 6 }}>
            <button type="submit" className="btn" style={smallBtn} disabled={busy}>
              保存
            </button>
            <button type="button" className="btn" style={smallBtn} onClick={() => setEditing(null)}>
              閉じる
            </button>
          </div>
        </form>
      ) : consults != null && !loadError ? (
        <button
          type="button"
          className="btn"
          style={{ ...smallBtn, marginTop: 6 }}
          onClick={() => open(null)}
        >
          ＋ 打診を追加
        </button>
      ) : null}
      {msg ? <div className="meta" style={{ marginTop: 6 }}>{msg}</div> : null}
    </div>
  );
}
