"use client";

import { useState, useTransition } from "react";
import {
  confirmOccupancy,
  type OccupancyPending,
} from "@/app/actions/occupancyConfirm";

/** 118 号室入居台帳: 送金明細と記録が食い違った号室だけを出す確認ボタン */
export default function OccupancyConfirmPanel({
  items,
}: {
  items: OccupancyPending[];
}) {
  const [done, setDone] = useState<Record<string, string>>({});
  const [reasons, setReasons] = useState<Record<string, string>>({});
  const [err, setErr] = useState<string | null>(null);
  const [pending, start] = useTransition();

  if (items.length === 0) return null;

  const act = (key: string, choice: "occupied" | "vacant" | "hold") =>
    start(async () => {
      setErr(null);
      const res = await confirmOccupancy({ key, choice, reason: reasons[key] });
      if (res.ok) {
        setDone((d) => ({ ...d, [key]: choice }));
      } else {
        setErr(res.error);
      }
    });

  const label = (c: string) =>
    c === "vacant" ? "空室" : c === "occupied" ? "入居" : "保留";

  return (
    <section className="prop-mgmt-summary" aria-label="入居・空室の確認待ち">
      <h2>入居・空室の確認待ち（118 号室入居台帳）</h2>
      <p className="meta">
        送金明細と号室の記録が食い違った号室だけ出ます。押した内容が号室の記録になります。
      </p>
      {err ? <p className="empty">{err}</p> : null}
      <ul className="prop-mgmt-list">
        {items.map((it) => (
          <li key={it.key}>
            <strong>
              {it.unit_id} · {it.ym}
            </strong>
            <span className="meta">
              {" "}
              — 今の記録: {label(it.current_status)} / 明細からの案:{" "}
              {label(it.suggested)} · {it.reason}
            </span>
            {it.evidence?.length ? (
              <div className="meta">根拠: {it.evidence.join(" / ")}</div>
            ) : null}
            {done[it.key] ? (
              <div>
                <strong>{label(done[it.key])}</strong> で記録しました
              </div>
            ) : (
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 4 }}>
                <input
                  type="text"
                  placeholder="理由（任意）"
                  value={reasons[it.key] || ""}
                  onChange={(e) =>
                    setReasons((r) => ({ ...r, [it.key]: e.target.value }))
                  }
                />
                <button disabled={pending} onClick={() => act(it.key, "occupied")}>
                  入居
                </button>
                <button disabled={pending} onClick={() => act(it.key, "vacant")}>
                  空室
                </button>
                <button disabled={pending} onClick={() => act(it.key, "hold")}>
                  保留
                </button>
              </div>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
