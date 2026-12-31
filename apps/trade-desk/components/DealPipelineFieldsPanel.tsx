"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { todayJst, daysUntil } from "@/lib/reDealStages";
import {
  FIELD_GROUP_LABEL,
  PIPELINE_FIELDS,
  fieldLabel,
  hasValue,
  isCheckPending,
  loanClauseState,
  numberOf,
  pendingChecksByDue,
  yieldAfterRepairCheck,
  type FieldGroup,
  type FieldValueRow,
  type PipelineField,
} from "@/lib/reDealFields";

/** 戸建ての工程一覧（アイテム612）— 物件の画面で field_values を見る・直す */

const input: React.CSSProperties = {
  fontSize: 13,
  padding: "3px 6px",
  border: "1px solid var(--line)",
  borderRadius: 4,
  width: "100%",
  boxSizing: "border-box",
};
const smallBtn: React.CSSProperties = { fontSize: 12, padding: "3px 8px" };
const box: React.CSSProperties = {
  border: "1px solid var(--line)",
  borderRadius: 6,
  padding: "8px 10px",
  marginTop: 8,
};

function shown(r: FieldValueRow | undefined): string {
  if (!r || !hasValue(r)) return "—";
  return String(r.value_text ?? r.value_number);
}

function dueBadge(due: string | null | undefined, today: string): string {
  if (!due) return "";
  const d = daysUntil(due, today);
  if (Number.isNaN(d)) return due;
  if (d < 0) return `${due}（${-d}日過ぎ）`;
  if (d === 0) return `${due}（今日）`;
  return `${due}（あと${d}日）`;
}

function FieldEditor({
  def,
  row,
  onSave,
}: {
  def: PipelineField;
  row: FieldValueRow | undefined;
  onSave: (body: Record<string, unknown>) => Promise<boolean>;
}) {
  const [open, setOpen] = useState(false);
  const [value, setValue] = useState("");
  const [excerpt, setExcerpt] = useState("");
  const [owner, setOwner] = useState("");
  const [due, setDue] = useState("");

  const start = () => {
    setValue(hasValue(row) ? String(row?.value_text ?? row?.value_number ?? "") : "");
    setExcerpt(row?.source_excerpt || "");
    setOwner(row?.check_owner || "");
    setDue(row?.check_due || "");
    setOpen(true);
  };

  if (!open) {
    return (
      <span style={{ display: "inline-flex", gap: 4 }}>
        <button type="button" style={smallBtn} onClick={start}>
          直す
        </button>
        {row && !row.verified_at && row.status !== "verified" ? (
          <button
            type="button"
            style={smallBtn}
            onClick={() => void onSave({ field_id: def.id, action: "verify" })}
          >
            確かめた
          </button>
        ) : null}
      </span>
    );
  }
  return (
    <div style={{ display: "grid", gap: 4, marginTop: 4 }}>
      <input
        style={input}
        type={def.valueType === "date" ? "date" : "text"}
        inputMode={def.valueType === "number" ? "decimal" : undefined}
        placeholder={def.hint || "値（未確認なら空のまま）"}
        value={value}
        onChange={(e) => setValue(e.target.value)}
      />
      <input
        style={input}
        placeholder="根拠（抜き書き・件数・URL）"
        value={excerpt}
        onChange={(e) => setExcerpt(e.target.value)}
      />
      <div style={{ display: "flex", gap: 4 }}>
        <input
          style={input}
          placeholder="担当"
          value={owner}
          onChange={(e) => setOwner(e.target.value)}
        />
        <input style={input} type="date" value={due} onChange={(e) => setDue(e.target.value)} />
      </div>
      <div style={{ display: "flex", gap: 4 }}>
        <button
          type="button"
          style={smallBtn}
          onClick={async () => {
            const body: Record<string, unknown> = {
              field_id: def.id,
              action: "save",
              source_excerpt: excerpt,
              check_owner: owner,
              check_due: due,
            };
            const before = hasValue(row) ? String(row?.value_text ?? row?.value_number ?? "") : "";
            if (value !== before) body.value = value;
            if (await onSave(body)) setOpen(false);
          }}
        >
          保存
        </button>
        <button type="button" style={smallBtn} onClick={() => setOpen(false)}>
          やめる
        </button>
      </div>
    </div>
  );
}

function FieldLine({
  def,
  row,
  today,
  onSave,
}: {
  def: PipelineField;
  row: FieldValueRow | undefined;
  today: string;
  onSave: (body: Record<string, unknown>) => Promise<boolean>;
}) {
  const verified = Boolean(row?.verified_at) || row?.status === "verified";
  return (
    <div style={{ padding: "4px 0", borderTop: "1px dashed var(--line)" }}>
      <div style={{ display: "flex", justifyContent: "space-between", gap: 6, flexWrap: "wrap" }}>
        <span style={{ fontSize: 13 }}>
          {def.label}: <strong>{shown(row)}</strong>
          {verified ? <span className="meta"> ✓確かめ済み</span> : null}
        </span>
        <FieldEditor def={def} row={row} onSave={onSave} />
      </div>
      {row?.source_excerpt ? (
        <div className="meta" style={{ fontSize: 12 }}>
          根拠: {row.source_excerpt}
        </div>
      ) : null}
      {row && (row.check_owner || row.check_due) ? (
        <div className="meta" style={{ fontSize: 12 }}>
          {verified ? "確かめた担当" : "確認待ち"}: {row.check_owner || "担当未定"}
          {row.check_due ? ` / ${dueBadge(row.check_due, today)}` : ""}
        </div>
      ) : null}
    </div>
  );
}

export default function DealPipelineFieldsPanel({ dealId }: { dealId: string }) {
  const [rows, setRows] = useState<FieldValueRow[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [saveErr, setSaveErr] = useState<string | null>(null);
  const today = todayJst();

  const load = useCallback(async () => {
    setErr(null);
    try {
      const res = await fetch(`/api/re/deals/${dealId}/fields`);
      const data = await res.json();
      if (!res.ok) {
        setErr(data.error || "読込失敗");
        return;
      }
      setRows(data.fields || []);
    } catch (e) {
      setErr(e instanceof Error ? e.message : "エラー");
    }
  }, [dealId]);

  useEffect(() => {
    void load();
  }, [load]);

  const onSave = useCallback(
    async (body: Record<string, unknown>) => {
      setSaveErr(null);
      const res = await fetch(`/api/re/deals/${dealId}/fields`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        setSaveErr(data.error || "保存できませんでした");
        return false;
      }
      await load();
      return true;
    },
    [dealId, load]
  );

  const byId = useMemo(() => new Map((rows || []).map((r) => [r.field_id, r])), [rows]);
  const pending = useMemo(() => pendingChecksByDue(rows || []), [rows]);

  if (err) {
    // 読めなかった時は「値なし」と見せない
    return (
      <div style={box}>
        <strong>工程一覧</strong>
        <p className="meta">読めませんでした: {err}</p>
      </div>
    );
  }
  if (!rows) {
    return (
      <div style={box}>
        <p className="meta">工程一覧を読み込み中…</p>
      </div>
    );
  }

  const yc = yieldAfterRepairCheck(rows);
  const loan = loanClauseState(rows);
  const loanNote =
    loan.kind === "missing"
      ? ` 🔴ローン特約に空あり（${loan.missing.map(fieldLabel).join("・")}）`
      : loan.kind === "cash"
        ? " 融資を使わない（現金）"
        : loan.kind === "unknown"
          ? " ローン特約: 融資を使うか未確認"
          : "";
  const manualCost = numberOf(byId.get("closing_costs_man"));
  const costLine =
    yc.costs.source === "missing"
      ? "諸費用は未入力（上限と15%検算は出しません）"
      : yc.costs.source === "parts"
        ? `諸費用 ${yc.costs.totalMan}万円（内訳${yc.costs.parts.length}件の合計${
            manualCost != null && manualCost !== yc.costs.totalMan ? `・手入力の合計${manualCost}万円は使っていない` : ""
          }）`
        : `諸費用 ${yc.costs.totalMan}万円（手入力の合計・内訳なし）`;
  const groupFields = (g: FieldGroup) => PIPELINE_FIELDS.filter((f) => f.group === g);

  return (
    <div style={box}>
      <strong>{FIELD_GROUP_LABEL.A}</strong>
      {groupFields("A")
        .filter((def) => !def.closingCostPart)
        .map((def) => (
          <FieldLine key={def.id} def={def} row={byId.get(def.id)} today={today} onSave={onSave} />
        ))}
      <details style={{ marginTop: 4 }}>
        <summary style={{ cursor: "pointer", fontSize: 13 }}>諸費用の内訳</summary>
        {groupFields("A")
          .filter((def) => def.closingCostPart)
          .map((def) => (
            <FieldLine key={def.id} def={def} row={byId.get(def.id)} today={today} onSave={onSave} />
          ))}
      </details>
      <div className="meta" style={{ fontSize: 12, marginTop: 4 }}>
        <div>{costLine}</div>
        <div>
          15%の検算（年家賃÷（指値の案＋修繕の実費＋諸費用））:{" "}
          {yc.computedPct == null
            ? `未計算（${yc.missing.join("・") || "入力"}が空）`
            : `${yc.computedPct}% ${yc.meets15 ? "✓15%以上" : "🔴15%未満"}`}
        </div>
        <div>
          指値の上限（保守家賃×12÷0.15−修繕の実費−諸費用）:{" "}
          {yc.capMan != null
            ? `${yc.capMan}万円`
            : `未計算（${yc.missing.filter((x) => x !== "指値の案").join("・")}が空）`}
        </div>
      </div>

      {pending.length ? (
        <div style={{ marginTop: 8 }}>
          <strong>確認待ち（次に確かめる日の近い順）</strong>
          <ul style={{ margin: "4px 0 0 18px", padding: 0 }}>
            {pending.map((r) => (
              <li key={r.field_id} style={{ fontSize: 13 }}>
                {r.check_due ? dueBadge(r.check_due, today) : "日未定"} — {fieldLabel(r.field_id)}（
                {r.check_owner || "担当未定"}）
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {(["B", "C", "D"] as const).map((g) => {
        const fs = groupFields(g);
        const filled = fs.filter((f) => hasValue(byId.get(f.id))).length;
        const waiting = fs.filter((f) => {
          const r = byId.get(f.id);
          return r ? isCheckPending(r) : false;
        }).length;
        return (
          <details key={g} style={{ marginTop: 8 }}>
            <summary style={{ cursor: "pointer", fontSize: 13 }}>
              {FIELD_GROUP_LABEL[g]}（{filled}/{fs.length}
              {waiting ? `・確認待ち${waiting}` : ""}）
              {g === "C" ? loanNote : ""}
            </summary>
            {fs.map((def) => (
              <FieldLine key={def.id} def={def} row={byId.get(def.id)} today={today} onSave={onSave} />
            ))}
          </details>
        );
      })}
      {saveErr ? (
        <p className="meta" style={{ color: "var(--high)" }}>
          {saveErr}
        </p>
      ) : null}
    </div>
  );
}
