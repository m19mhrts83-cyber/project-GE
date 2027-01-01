"use client";

import { useState } from "react";
import Link from "next/link";
import {
  type PursueDealFields,
  type S3InvestigationData,
  type DealAttachmentInfo,
  type YieldDisplayInfo,
  type LandValueDisplayInfo,
  getYieldDisplayInfo,
  getLandValueDisplayInfo,
  getDealAttachments,
  getOpsConsultBadge,
} from "@/lib/reDealPursue";

type Props = {
  deals: PursueDealFields[];
  currentTab?: string;
};

async function queueOpsFormDraft(dealId: string): Promise<string> {
  const res = await fetch(`/api/re/deals/${dealId}/inquiry`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ action: "form_draft" }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(
      typeof data?.error === "string" ? data.error : "フォーム下書きのキューに失敗"
    );
  }
  return "運営相談フォーム下書きをキューしました（Mac実行後ドロワーに反映）";
}

async function queueOpsFormFill(dealId: string): Promise<string> {
  const res = await fetch(`/api/re/deals/${dealId}/inquiry`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ action: "form_fill" }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(
      typeof data?.error === "string" ? data.error : "フォーム転記のキューに失敗"
    );
  }
  return "運営フォームへ転記をキューしました（入力のみ・送信なし。Mac実行後ブラウザで確認）";
}

function verdictBadge(verdict?: string) {
  const v = (verdict || "").toLowerCase();
  if (v === "go") {
    return {
      label: "GO (推進)",
      bg: "var(--ok-soft)",
      border: "var(--ok-line)",
      color: "var(--ok)",
    };
  }
  if (v === "hold") {
    return {
      label: "HOLD (保留・要確認)",
      bg: "var(--warn-soft)",
      border: "var(--warn-line)",
      color: "var(--med)",
    };
  }
  if (v === "pass") {
    return {
      label: "PASS (見送り)",
      bg: "var(--bad-soft)",
      border: "var(--bad-line)",
      color: "var(--high)",
    };
  }
  return {
    label: verdict || "調査済",
    bg: "var(--info-soft)",
    border: "var(--info-line)",
    color: "var(--info)",
  };
}

function getAttachmentLabel(fn: string, kind?: string | null) {
  if (
    kind === "mysoku" ||
    kind === "maisoku" ||
    fn.includes("中古戸建") ||
    fn.includes("マイソク") ||
    fn.includes("図面") ||
    fn.includes("概要書")
  ) {
    let clean = fn.replace(/\.PDF|\.pdf/gi, "");
    if (clean.includes("向山89_物件概要書")) clean = "89番 概要書(マイソク)";
    else if (clean.includes("向山78_物件概要書")) clean = "78番 概要書(マイソク)";
    else if (clean.length > 16) clean = clean.slice(0, 15) + "…";
    return { label: `📄 ${clean}`, highlight: true, bg: "var(--info-soft)", border: "var(--info-line)", color: "var(--info)" };
  }
  if (kind === "contract" || fn.includes("契約書")) {
    return { label: "📑 賃貸借契約書", highlight: true, bg: "var(--plum-soft)", border: "var(--plum-line)", color: "var(--plum)" };
  }
  if (fn.includes("評価証明")) {
    return { label: "📋 評価証明書", highlight: false, bg: "var(--ok-soft)", border: "var(--ok-line)", color: "var(--ok)" };
  }
  if (fn.includes("謄本") || fn.includes("公図") || fn.includes("測量図")) {
    let clean = fn.replace(/\(白塗り\)|\.PDF|\.pdf/gi, "");
    if (clean.length > 16) clean = clean.slice(0, 15) + "…";
    return { label: `📐 ${clean}`, highlight: false, bg: "var(--card-soft)", border: "var(--line)", color: "var(--ink)" };
  }
  if (fn.includes("住宅地図") || fn.includes("地図")) {
    let clean = fn.replace(/\.PDF|\.pdf/gi, "");
    if (clean.includes("向山89")) clean = "89番 住宅地図";
    else if (clean.includes("向山78")) clean = "78番 住宅地図";
    else if (clean.length > 16) clean = clean.slice(0, 15) + "…";
    return { label: `🗺️ ${clean}`, highlight: false, bg: "var(--ok-soft)", border: "var(--ok-line)", color: "var(--ok)" };
  }
  if (fn.includes("写真")) {
    let clean = fn.replace(/\.PDF|\.pdf/gi, "");
    if (clean.includes("向山89")) clean = "89番 写真PDF";
    else if (clean.includes("向山78")) clean = "78番 写真PDF";
    else if (clean.length > 16) clean = clean.slice(0, 15) + "…";
    return { label: `📷 ${clean}`, highlight: false, bg: "var(--warn-soft)", border: "var(--warn-line)", color: "var(--med)" };
  }
  if (fn.includes("レポート")) {
    let clean = fn.replace(/\.PDF|\.pdf/gi, "").replace(/向山89_/, "");
    if (clean.length > 16) clean = clean.slice(0, 15) + "…";
    return { label: `📊 ${clean}`, highlight: false, bg: "var(--plum-soft)", border: "var(--plum-line)", color: "var(--plum)" };
  }
  let clean = fn.replace(/\.PDF|\.pdf/gi, "");
  if (clean.length > 15) clean = clean.slice(0, 14) + "…";
  return { label: `📎 ${clean}`, highlight: false, bg: "var(--card-soft)", border: "var(--line)", color: "var(--muted)" };
}

export default function DetailedInvestigatedDealsSection({
  deals,
  currentTab,
}: Props) {
  const [viewMode, setViewMode] = useState<"table" | "cards">("table");
  const [expandedQuestionsDealId, setExpandedQuestionsDealId] = useState<
    string | null
  >(null);
  const [copyFeedback, setCopyFeedback] = useState<string | null>(null);
  const [formDraftBusyId, setFormDraftBusyId] = useState<string | null>(null);
  const [formDraftMsg, setFormDraftMsg] = useState<string | null>(null);

  if (deals.length === 0) return null;

  function getDealHref(id: string) {
    const q = new URLSearchParams();
    if (currentTab) q.set("tab", currentTab);
    q.set("deal", id);
    return `/realestate/deals?${q.toString()}`;
  }

  function copyText(text: string, label: string) {
    if (typeof navigator !== "undefined" && navigator.clipboard) {
      navigator.clipboard.writeText(text);
      setCopyFeedback(label);
      setTimeout(() => setCopyFeedback(null), 2000);
    }
  }

  async function onOpsFormFill(dealId: string, title: string) {
    setFormDraftBusyId(dealId);
    setFormDraftMsg(null);
    try {
      const msg = await queueOpsFormFill(dealId);
      setFormDraftMsg(`${title.slice(0, 28)}… ${msg}`);
    } catch (e) {
      setFormDraftMsg(e instanceof Error ? e.message : "エラー");
    } finally {
      setFormDraftBusyId(null);
    }
  }

  async function onOpsFormDraft(dealId: string, title: string) {
    setFormDraftBusyId(dealId);
    setFormDraftMsg(null);
    try {
      const msg = await queueOpsFormDraft(dealId);
      setFormDraftMsg(`${title.slice(0, 28)}… ${msg}`);
    } catch (e) {
      setFormDraftMsg(e instanceof Error ? e.message : "エラー");
    } finally {
      setFormDraftBusyId(null);
    }
  }

  return (
    <div
      id="detailed-investigated"
      className="card"
      style={{
        marginBottom: 20,
        borderColor: "var(--info-line)",
        background: "var(--card-soft)",
        borderWidth: 2,
        boxShadow: "0 4px 12px rgba(31, 45, 37, 0.06)",
      }}
    >
      <header
        style={{
          display: "flex",
          flexWrap: "wrap",
          alignItems: "baseline",
          gap: 12,
          justifyContent: "space-between",
          borderBottom: "1px solid var(--info-line)",
          paddingBottom: 10,
          marginBottom: 10,
        }}
      >
        <div>
          <span
            style={{
              display: "inline-block",
              background: "var(--accent)",
              color: "#fff",
              fontSize: "var(--deals-sub)",
              fontWeight: 700,
              padding: "2px 8px",
              borderRadius: 4,
              marginRight: 8,
              letterSpacing: 0.5,
            }}
          >
            Grok × Obsidian 連携
          </span>
          <strong style={{ fontSize: 16, color: "var(--ink)" }}>
            📌 詳細調査済・内見＆相談検討（{deals.length}件
            {deals.filter((x) => {
              const s = getOpsConsultBadge(x).stage;
              return s === "submitted" || s === "answered";
            }).length
              ? `／運営相談済 ${
                  deals.filter((x) => {
                    const s = getOpsConsultBadge(x).stage;
                    return s === "submitted" || s === "answered";
                  }).length
                }`
              : ""}
            ）
          </strong>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          {copyFeedback ? (
            <span
              style={{
                fontSize: "var(--deals-sub)",
                color: "var(--ok)",
                background: "var(--ok-soft)",
                padding: "2px 8px",
                borderRadius: 4,
              }}
            >
              ✅ {copyFeedback} をコピーしました
            </span>
          ) : null}
          <div
            style={{
              display: "inline-flex",
              borderRadius: 6,
              border: "1px solid var(--line)",
              overflow: "hidden",
              fontSize: "var(--deals-sub)",
            }}
          >
            <button
              type="button"
              onClick={() => setViewMode("table")}
              style={{
                padding: "4px 10px",
                border: "none",
                background: viewMode === "table" ? "var(--accent)" : "var(--card)",
                color: viewMode === "table" ? "#fff" : "var(--muted)",
                fontWeight: viewMode === "table" ? 600 : 400,
                cursor: "pointer",
              }}
            >
              横並び一覧
            </button>
            <button
              type="button"
              onClick={() => setViewMode("cards")}
              style={{
                padding: "4px 10px",
                border: "none",
                background: viewMode === "cards" ? "var(--accent)" : "var(--card)",
                color: viewMode === "cards" ? "#fff" : "var(--muted)",
                fontWeight: viewMode === "cards" ? 600 : 400,
                cursor: "pointer",
              }}
            >
              並列カード比較
            </button>
          </div>
        </div>
      </header>

      <div className="meta" style={{ marginTop: 2, marginBottom: 12 }}>
        <p style={{ margin: 0 }}>
          <strong>「内見に行くか」「神大家さん運営へ相談するか」</strong>の判断材料として、調査結果と<strong>マイソクPDF・利回り</strong>を横並びで比較・確認できます。
        </p>
        <p style={{ margin: "4px 0 0" }}>
          運営相談は各行の<strong>「運営フォームへ転記」</strong>で os7 に自動入力できます（送信は手元確認後のみ。下書き再生成はドロワーから）。
        </p>
        <details style={{ marginTop: 4 }}>
          <summary style={{ cursor: "pointer" }}>この一覧の詳しい説明</summary>
          <p style={{ margin: "4px 0 0" }}>
            問合せ返信を受け、Grok bot（S3需給三次・S5ペルソナ）で精査し、Obsidianに詳細レポートが蓄積された物件です。
            運営相談の段階は行の<strong>「運営相談」バッジ</strong>で区分します（まだ／下書き／転記済／相談済・回答待ち／回答あり）。
            送信後はドロワーの<strong>「運営相談を送信した」</strong>で記録してください。
          </p>
        </details>
        {formDraftMsg ? (
          <p style={{ margin: "6px 0 0", color: "var(--info)" }}>{formDraftMsg}</p>
        ) : null}
      </div>

      {viewMode === "table" ? (
        <div
          style={{
            overflowX: "auto",
            border: "1px solid var(--info-line)",
            borderRadius: 6,
            background: "var(--card)",
          }}
        >
          <table
            style={{
              margin: 0,
              width: "100%",
              minWidth: 1280,
              borderCollapse: "collapse",
              fontSize: 14,
            }}
          >
            <thead>
              <tr style={{ background: "var(--info-soft)", borderBottom: "2px solid var(--info-line)" }}>
                <th style={{ padding: "8px 6px", width: 48, textAlign: "center" }}>No.</th>
                <th style={{ padding: "8px 10px", width: 105 }}>Grok判定</th>
                <th style={{ padding: "8px 10px", width: 110 }}>運営相談</th>
                <th style={{ padding: "8px 10px", width: 190 }}>物件 / 所在地</th>
                <th style={{ padding: "8px 10px", width: 165 }}>価格 / 利回り / 土地値</th>
                <th style={{ padding: "8px 10px", width: 160 }}>返信・マイソクPDF</th>
                <th style={{ padding: "8px 10px", width: 130 }}>想定家賃 (S3需給)</th>
                <th style={{ padding: "8px 10px", width: 130 }}>ペルソナ (S5)</th>
                <th style={{ padding: "8px 10px", width: 150 }}>本線リスク・論点</th>
                <th style={{ padding: "8px 10px", width: 125 }}>ヒアリング事項</th>
                <th style={{ padding: "8px 10px", width: 75 }}>詳細</th>
              </tr>
            </thead>
            <tbody>
              {deals.map((d, index) => {
                const serialNo = index + 1;
                const sj = (d.summary_json as Record<string, unknown>) || {};
                const s3 = (sj.s3_investigation as S3InvestigationData) || {};
                const vStyle = verdictBadge(s3.verdict);
                const isQuestionsExpanded = expandedQuestionsDealId === d.id;
                const yieldInfo = getYieldDisplayInfo(d);
                const landInfo = getLandValueDisplayInfo(d);
                const attachments = getDealAttachments(d);
                const hasReply = d.inquiry_status === "has_reply" || attachments.length > 0;

                const priceStr =
                  d.price_man != null
                    ? `${d.price_man}万円`
                    : s3.structure && s3.structure.includes("万")
                    ? s3.structure.match(/\d+万/)?.[0] || "—"
                    : "—";

                const obsidianFile = s3.filename || "";
                const obsidianUri = obsidianFile
                  ? `obsidian://open?vault=500_Obsidian_r1&file=${encodeURIComponent(
                      `01_Journaling/☆Real_Estate_Pick/${obsidianFile.replace(/\.md$/, "")}`
                    )}`
                  : null;

                return (
                  <tr
                    key={`inv-${d.id}`}
                    style={{
                      borderBottom: "1px solid var(--line)",
                      background: isQuestionsExpanded ? "var(--card-soft)" : "var(--card)",
                    }}
                  >
                    {/* 0. シリアルナンバー */}
                    <td style={{ padding: "10px 4px", verticalAlign: "top", textAlign: "center" }}>
                      <span
                        style={{
                          display: "inline-block",
                          padding: "2px 6px",
                          borderRadius: 4,
                          fontSize: "var(--deals-sub)",
                          fontWeight: 800,
                          background: "var(--accent-deep)",
                          color: "#fff",
                          minWidth: 32,
                        }}
                      >
                        #{serialNo}
                      </span>
                    </td>

                    {/* 1. Grok判定 */}
                    <td style={{ padding: "10px 8px", verticalAlign: "top" }}>
                      <div
                        style={{
                          display: "inline-block",
                          padding: "3px 8px",
                          borderRadius: 4,
                          fontSize: "var(--deals-sub)",
                          fontWeight: 700,
                          background: vStyle.bg,
                          color: vStyle.color,
                          border: `1px solid ${vStyle.border}`,
                          marginBottom: 4,
                        }}
                      >
                        {vStyle.label}
                      </div>
                      {s3.verdict_reason ? (
                        <div
                          style={{
                            fontSize: "var(--deals-sub)",
                            color: "var(--muted)",
                            lineHeight: 1.35,
                            marginTop: 4,
                          }}
                          title={s3.verdict_reason}
                        >
                          {s3.verdict_reason.length > 55
                            ? `${s3.verdict_reason.slice(0, 52)}…`
                            : s3.verdict_reason}
                        </div>
                      ) : null}
                    </td>

                    {/* 1b. 運営相談 */}
                    <td style={{ padding: "10px 8px", verticalAlign: "top" }}>
                      {(() => {
                        const ops = getOpsConsultBadge(d);
                        return (
                          <span
                            style={{
                              display: "inline-block",
                              padding: "3px 8px",
                              borderRadius: 4,
                              fontSize: "var(--deals-sub)",
                              fontWeight: 700,
                              background: ops.bg,
                              color: ops.color,
                              border: `1px solid ${ops.border}`,
                              whiteSpace: "nowrap",
                            }}
                            title={
                              ops.submittedAt
                                ? `送信: ${ops.submittedAt}`
                                : "神大家運営相談（買うべきか）"
                            }
                          >
                            {ops.label}
                          </span>
                        );
                      })()}
                    </td>

                    {/* 2. 物件 / 所在地 */}
                    <td style={{ padding: "10px 8px", verticalAlign: "top" }}>
                      <div style={{ fontWeight: 600, color: "var(--ink)", marginBottom: 3 }}>
                        <Link
                          href={getDealHref(d.id)}
                          style={{ color: "var(--ink)", textDecoration: "none" }}
                          onMouseOver={(e) => (e.currentTarget.style.textDecoration = "underline")}
                          onMouseOut={(e) => (e.currentTarget.style.textDecoration = "none")}
                        >
                          {d.title}
                        </Link>
                      </div>
                      {s3.address ? (
                        <div style={{ fontSize: "var(--deals-sub)", color: "var(--muted)", marginBottom: 4 }}>
                          📍 {s3.address}
                        </div>
                      ) : null}
                      <div style={{ display: "flex", flexWrap: "wrap", gap: 6, alignItems: "center", whiteSpace: "nowrap" }}>
                        {s3.portal_url ? (
                          <a
                            href={s3.portal_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            style={{
                              fontSize: "var(--deals-sub)",
                              color: "var(--accent)",
                              textDecoration: "underline",
                            }}
                          >
                            ポータル掲載 ↗
                          </a>
                        ) : null}
                        {obsidianUri ? (
                          <a
                            href={obsidianUri}
                            title="Obsidianアプリでノートを開く"
                            style={{
                              fontSize: "var(--deals-sub)",
                              color: "var(--plum)",
                              background: "var(--plum-soft)",
                              padding: "1px 6px",
                              borderRadius: 4,
                              textDecoration: "none",
                              border: "1px solid var(--plum-line)",
                            }}
                          >
                            📓 Obsidian
                          </a>
                        ) : null}
                      </div>
                    </td>

                    {/* 3. 価格 / 利回り / 土地値 */}
                    <td style={{ padding: "10px 8px", verticalAlign: "top" }}>
                      <div style={{ fontWeight: 700, color: "var(--ink)", fontSize: 14 }}>
                        {priceStr}
                      </div>
                      <div style={{ marginTop: 4 }}>
                        <span
                          style={{
                            display: "inline-block",
                            padding: "2px 6px",
                            borderRadius: 4,
                            fontSize: "var(--deals-sub)",
                            fontWeight: 700,
                            background: yieldInfo.badgeBg,
                            color: yieldInfo.badgeColor,
                            border: `1px solid ${yieldInfo.badgeBorder}`,
                          }}
                        >
                          {yieldInfo.label}
                        </span>
                      </div>
                      {yieldInfo.monthlyRentStr ? (
                        <div style={{ fontSize: "var(--deals-sub)", color: "var(--ok)", marginTop: 2, fontWeight: 500 }}>
                          {yieldInfo.monthlyRentStr}
                        </div>
                      ) : null}
                      {yieldInfo.notes ? (
                        <div style={{ fontSize: "var(--deals-sub)", color: "var(--muted)", marginTop: 1 }}>
                          {yieldInfo.notes}
                        </div>
                      ) : null}

                      {/* 土地値情報 */}
                      {landInfo.hasData ? (
                        <div
                          style={{
                            marginTop: 6,
                            paddingTop: 5,
                            borderTop: "1px dashed var(--line)",
                          }}
                        >
                          <div style={{ display: "flex", alignItems: "center", gap: 4, flexWrap: "wrap" }}>
                            <span
                              style={{
                                display: "inline-block",
                                padding: "1px 6px",
                                borderRadius: 4,
                                fontSize: "var(--deals-sub)",
                                fontWeight: 800,
                                background: landInfo.badgeBg,
                                color: landInfo.badgeColor,
                                border: `1px solid ${landInfo.badgeBorder}`,
                              }}
                              title={landInfo.notes || ""}
                            >
                              {landInfo.badgeLabel}
                            </span>
                            {landInfo.basisUrl ? (
                              <a
                                href={landInfo.basisUrl}
                                target="_blank"
                                rel="noopener noreferrer"
                                style={{
                                  fontSize: "var(--deals-sub)",
                                  color: "var(--accent)",
                                  textDecoration: "underline",
                                }}
                                title="路線価図を開く"
                              >
                                路線図↗
                              </a>
                            ) : null}
                          </div>
                          {landInfo.appraisalManStr ? (
                            <div style={{ fontSize: "var(--deals-sub)", color: "var(--ink)", marginTop: 2, fontWeight: 700 }}>
                              積算: {landInfo.appraisalManStr}
                            </div>
                          ) : null}
                          {landInfo.tsuboPriceStr ? (
                            <div style={{ fontSize: "var(--deals-sub)", color: "var(--muted)", marginTop: 1 }}>
                              {landInfo.tsuboPriceStr}
                            </div>
                          ) : null}
                          {landInfo.landAreaStr ? (
                            <div style={{ fontSize: "var(--deals-sub)", color: "var(--muted)" }} title={landInfo.landAreaStr}>
                              地積: {landInfo.landAreaStr.split("（")[0]}
                            </div>
                          ) : null}
                        </div>
                      ) : (
                        <div style={{ marginTop: 4, fontSize: "var(--deals-sub)", color: "var(--muted)" }}>
                          土地値: 未算定
                        </div>
                      )}
                    </td>

                    {/* 4. 返信・マイソクPDF */}
                    <td style={{ padding: "10px 8px", verticalAlign: "top" }}>
                      <div style={{ marginBottom: 4 }}>
                        {hasReply ? (
                          <span
                            style={{
                              display: "inline-block",
                              padding: "2px 6px",
                              borderRadius: 4,
                              fontSize: "var(--deals-sub)",
                              fontWeight: 700,
                              background: "var(--ok-soft)",
                              color: "var(--ok)",
                              border: "1px solid var(--ok-line)",
                            }}
                          >
                            ✅ 返信受領・資料あり
                          </span>
                        ) : (
                          <span
                            style={{
                              display: "inline-block",
                              padding: "2px 6px",
                              borderRadius: 4,
                              fontSize: "var(--deals-sub)",
                              background: "var(--info-soft)",
                              color: "var(--info)",
                              border: "1px solid var(--info-line)",
                            }}
                          >
                            📨 返信待ち (未着)
                          </span>
                        )}
                      </div>

                      {attachments.length > 0 ? (
                        <div
                          style={{
                            display: "flex",
                            flexDirection: "column",
                            gap: 3,
                            maxHeight: 180,
                            overflowY: "auto",
                            paddingRight: 4,
                          }}
                        >
                          {attachments.map((a, idx) => {
                            const meta = getAttachmentLabel(a.filename, a.kind);
                            if (a.open_url) {
                              return (
                                <a
                                  key={`att-${idx}`}
                                  href={a.open_url}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  title={`${a.filename} をGoogle Driveで開く`}
                                  style={{
                                    display: "inline-block",
                                    fontSize: "var(--deals-sub)",
                                    padding: "2px 6px",
                                    borderRadius: 4,
                                    textDecoration: "none",
                                    background: meta.bg,
                                    color: meta.color,
                                    border: `1px solid ${meta.border}`,
                                    fontWeight: meta.highlight ? 600 : 400,
                                  }}
                                >
                                  {meta.label} ↗
                                </a>
                              );
                            }
                            return (
                              <span
                                key={`att-${idx}`}
                                style={{
                                  fontSize: "var(--deals-sub)",
                                  color: "var(--muted)",
                                  padding: "1px 4px",
                                }}
                              >
                                {meta.label}
                              </span>
                            );
                          })}
                        </div>
                      ) : (
                        <div style={{ fontSize: "var(--deals-sub)", color: "var(--muted)", marginTop: 4 }}>
                          受領PDF未着
                        </div>
                      )}
                    </td>

                    {/* 5. 想定家賃 (S3需給) */}
                    <td style={{ padding: "10px 8px", verticalAlign: "top" }}>
                      <div style={{ fontWeight: 700, color: "var(--ink)" }}>
                        {s3.expected_rent ? (
                          s3.expected_rent.length > 40
                            ? s3.expected_rent.slice(0, 38) + "…"
                            : s3.expected_rent
                        ) : (
                          <span style={{ color: "var(--muted)" }}>—</span>
                        )}
                      </div>
                      <div style={{ fontSize: "var(--deals-sub)", color: "var(--muted)", marginTop: 2 }}>
                        需給三次判断済
                      </div>
                    </td>

                    {/* 6. ペルソナ (S5) */}
                    <td style={{ padding: "10px 8px", verticalAlign: "top" }}>
                      {s3.persona?.target_class ? (
                        <div style={{ fontWeight: 600, color: "var(--ink)", fontSize: "var(--deals-sub)" }}>
                          {s3.persona.target_class}
                          {s3.persona.age ? ` (${s3.persona.age})` : ""}
                        </div>
                      ) : null}
                      {s3.persona?.layout || s3.persona?.parking ? (
                        <div style={{ fontSize: "var(--deals-sub)", color: "var(--muted)", marginTop: 2 }}>
                          {s3.persona.layout ? `間取: ${s3.persona.layout} ` : ""}
                          {s3.persona.parking ? `駐車: ${s3.persona.parking}` : ""}
                        </div>
                      ) : s3.s5_persona_line ? (
                        <div style={{ fontSize: "var(--deals-sub)", color: "var(--muted)" }}>
                          {s3.s5_persona_line.slice(0, 40)}…
                        </div>
                      ) : (
                        <span style={{ color: "var(--muted)", fontSize: "var(--deals-sub)" }}>—</span>
                      )}
                    </td>

                    {/* 7. 本線リスク・論点 */}
                    <td style={{ padding: "10px 8px", verticalAlign: "top" }}>
                      <div
                        style={{
                          fontSize: "var(--deals-sub)",
                          color: s3.key_risk ? "var(--med)" : "var(--muted)",
                          background: s3.key_risk ? "var(--warn-soft)" : "transparent",
                          padding: s3.key_risk ? "4px 6px" : 0,
                          borderRadius: 4,
                          border: s3.key_risk ? "1px solid var(--warn-line)" : "none",
                        }}
                      >
                        {s3.key_risk ? (
                          <>
                            <strong>⚠️ 注目:</strong> {s3.key_risk}
                          </>
                        ) : (
                          <span style={{ color: "var(--muted)" }}>特記リスクなし</span>
                        )}
                      </div>
                    </td>

                    {/* 8. ヒアリング確認事項 */}
                    <td style={{ padding: "10px 8px", verticalAlign: "top" }}>
                      {s3.hearing_questions && s3.hearing_questions.length > 0 ? (
                        <div>
                          <div style={{ fontSize: "var(--deals-sub)", color: "var(--info)", fontWeight: 600 }}>
                            {s3.hearing_questions.length}項目の確認事項
                          </div>
                          <button
                            type="button"
                            onClick={() =>
                              setExpandedQuestionsDealId(
                                isQuestionsExpanded ? null : d.id
                              )
                            }
                            style={{
                              marginTop: 4,
                              fontSize: "var(--deals-sub)",
                              background: isQuestionsExpanded ? "var(--accent)" : "var(--info-soft)",
                              color: isQuestionsExpanded ? "#fff" : "var(--info)",
                              border: "none",
                              borderRadius: 4,
                              padding: "2px 8px",
                              cursor: "pointer",
                            }}
                          >
                            {isQuestionsExpanded ? "▲ 閉じる" : "▼ 質問を見る"}
                          </button>
                        </div>
                      ) : (
                        <span style={{ color: "var(--muted)", fontSize: "var(--deals-sub)" }}>なし</span>
                      )}
                    </td>

                    {/* 9. 操作 */}
                    <td style={{ padding: "10px 8px", verticalAlign: "top", textAlign: "right" }}>
                      <div style={{ display: "flex", flexDirection: "column", gap: 4, alignItems: "flex-end" }}>
                        <button
                          type="button"
                          disabled={formDraftBusyId === d.id}
                          onClick={() =>
                            onOpsFormFill(d.id, String(d.title || "物件"))
                          }
                          style={{
                            fontSize: "var(--deals-sub)",
                            padding: "3px 8px",
                            background: formDraftBusyId === d.id ? "var(--accent)" : "var(--accent)",
                            color: "#fff",
                            border: "none",
                            borderRadius: 4,
                            cursor: formDraftBusyId === d.id ? "wait" : "pointer",
                            whiteSpace: "nowrap",
                          }}
                        >
                          {formDraftBusyId === d.id ? "…" : "運営フォームへ転記"}
                        </button>
                        <button
                          type="button"
                          disabled={formDraftBusyId === d.id}
                          onClick={() =>
                            onOpsFormDraft(d.id, String(d.title || "物件"))
                          }
                          style={{
                            fontSize: "var(--deals-sub)",
                            padding: "2px 6px",
                            background: "var(--card)",
                            color: "var(--info)",
                            border: "1px solid var(--info-line)",
                            borderRadius: 4,
                            cursor: formDraftBusyId === d.id ? "wait" : "pointer",
                            whiteSpace: "nowrap",
                          }}
                        >
                          下書き再生成
                        </button>
                        <Link
                          href={getDealHref(d.id)}
                          className="btn"
                          style={{
                            fontSize: "var(--deals-sub)",
                            padding: "3px 10px",
                            display: "inline-block",
                            whiteSpace: "nowrap",
                          }}
                        >
                          詳細開く
                        </Link>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : (
        /* カード並列比較モード */
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(min(340px, 100%), 1fr))",
            gap: 16,
          }}
        >
          {deals.map((d, index) => {
            const serialNo = index + 1;
            const sj = (d.summary_json as Record<string, unknown>) || {};
            const s3 = (sj.s3_investigation as S3InvestigationData) || {};
            const vStyle = verdictBadge(s3.verdict);
            const yieldInfo = getYieldDisplayInfo(d);
            const landInfo = getLandValueDisplayInfo(d);
            const attachments = getDealAttachments(d);
            const hasReply = d.inquiry_status === "has_reply" || attachments.length > 0;
            const obsidianFile = s3.filename || "";
            const obsidianUri = obsidianFile
              ? `obsidian://open?vault=500_Obsidian_r1&file=${encodeURIComponent(
                  `01_Journaling/☆Real_Estate_Pick/${obsidianFile.replace(/\.md$/, "")}`
                )}`
              : null;

            return (
              <div
                key={`card-${d.id}`}
                style={{
                  border: "1px solid var(--info-line)",
                  borderRadius: 8,
                  background: "var(--card)",
                  padding: 14,
                  display: "flex",
                  flexDirection: "column",
                  justifyContent: "space-between",
                  boxShadow: "0 2px 6px rgba(0,0,0,0.03)",
                }}
              >
                <div>
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "flex-start",
                      flexWrap: "wrap",
                      gap: 6,
                      marginBottom: 8,
                    }}
                  >
                    <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 6, whiteSpace: "nowrap" }}>
                      <span
                        style={{
                          background: "var(--accent-deep)",
                          color: "#fff",
                          fontSize: "var(--deals-sub)",
                          fontWeight: 800,
                          padding: "2px 7px",
                          borderRadius: 4,
                        }}
                      >
                        #{serialNo}
                      </span>
                      <span
                        style={{
                          padding: "2px 8px",
                          borderRadius: 4,
                          fontSize: "var(--deals-sub)",
                          fontWeight: 700,
                          background: vStyle.bg,
                          color: vStyle.color,
                          border: `1px solid ${vStyle.border}`,
                        }}
                      >
                        {vStyle.label}
                      </span>
                      {(() => {
                        const ops = getOpsConsultBadge(d);
                        return (
                          <span
                            style={{
                              padding: "2px 8px",
                              borderRadius: 4,
                              fontSize: "var(--deals-sub)",
                              fontWeight: 700,
                              background: ops.bg,
                              color: ops.color,
                              border: `1px solid ${ops.border}`,
                            }}
                          >
                            {ops.label}
                          </span>
                        );
                      })()}
                    </div>
                    <div style={{ textAlign: "right", marginLeft: "auto" }}>
                      <span style={{ fontWeight: 700, fontSize: 16, color: "var(--ink)" }}>
                        {d.price_man != null ? `${d.price_man}万円` : "—"}
                      </span>
                      <div style={{ marginTop: 2, display: "flex", gap: 4, justifyContent: "flex-end", flexWrap: "wrap" }}>
                        <span
                          style={{
                            padding: "1px 6px",
                            borderRadius: 4,
                            fontSize: "var(--deals-sub)",
                            fontWeight: 700,
                            background: yieldInfo.badgeBg,
                            color: yieldInfo.badgeColor,
                            border: `1px solid ${yieldInfo.badgeBorder}`,
                          }}
                        >
                          {yieldInfo.label}
                        </span>
                        {landInfo.hasData ? (
                          <span
                            style={{
                              padding: "1px 6px",
                              borderRadius: 4,
                              fontSize: "var(--deals-sub)",
                              fontWeight: 800,
                              background: landInfo.badgeBg,
                              color: landInfo.badgeColor,
                              border: `1px solid ${landInfo.badgeBorder}`,
                            }}
                            title={landInfo.notes || ""}
                          >
                            {landInfo.badgeLabel}
                          </span>
                        ) : null}
                      </div>
                      {landInfo.appraisalManStr ? (
                        <div style={{ fontSize: "var(--deals-sub)", color: "var(--muted)", marginTop: 1, fontWeight: 600 }}>
                          積算: {landInfo.appraisalManStr}
                          {landInfo.tsuboPriceStr ? ` (${landInfo.tsuboPriceStr.split(" ")[0]})` : ""}
                        </div>
                      ) : null}
                    </div>
                  </div>

                  <strong style={{ fontSize: 14, color: "var(--ink)", display: "block", marginBottom: 4 }}>
                    <Link href={getDealHref(d.id)} style={{ color: "var(--ink)", textDecoration: "none" }}>
                      {d.title}
                    </Link>
                  </strong>

                  {s3.address ? (
                    <div style={{ fontSize: "var(--deals-sub)", color: "var(--muted)", marginBottom: 8 }}>
                      📍 {s3.address}
                    </div>
                  ) : null}

                  {/* 返信状況・マイソクPDFカード */}
                  <div
                    style={{
                      padding: "8px 10px",
                      borderRadius: 6,
                      background: hasReply ? "var(--ok-soft)" : "var(--card-soft)",
                      border: `1px solid ${hasReply ? "var(--ok-line)" : "var(--line)"}`,
                      marginBottom: 10,
                    }}
                  >
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
                      <span style={{ fontSize: "var(--deals-sub)", fontWeight: 700, color: hasReply ? "var(--ok)" : "var(--muted)" }}>
                        {hasReply ? "✅ 仲介会社返信・マイソク受領済" : "📨 問合せ返信待ち（資料未着）"}
                      </span>
                      {yieldInfo.monthlyRentStr ? (
                        <span style={{ fontSize: "var(--deals-sub)", color: "var(--ok)", fontWeight: 600 }}>
                          {yieldInfo.monthlyRentStr}
                        </span>
                      ) : null}
                    </div>

                    {attachments.length > 0 ? (
                      <div style={{ display: "flex", flexWrap: "wrap", gap: 4, marginTop: 4 }}>
                        {attachments.map((a, idx) => {
                          const meta = getAttachmentLabel(a.filename, a.kind);
                          if (a.open_url) {
                            return (
                              <a
                                key={`card-att-${idx}`}
                                href={a.open_url}
                                target="_blank"
                                rel="noopener noreferrer"
                                style={{
                                  fontSize: "var(--deals-sub)",
                                  padding: "2px 8px",
                                  borderRadius: 4,
                                  textDecoration: "none",
                                  background: meta.bg,
                                  color: meta.color,
                                  border: `1px solid ${meta.border}`,
                                  fontWeight: meta.highlight ? 600 : 400,
                                }}
                              >
                                {meta.label} ↗
                              </a>
                            );
                          }
                          return null;
                        })}
                      </div>
                    ) : null}
                  </div>

                  {s3.verdict_reason ? (
                    <div
                      style={{
                        fontSize: "var(--deals-sub)",
                        color: "var(--ink)",
                        background: "var(--card-soft)",
                        padding: "6px 8px",
                        borderRadius: 4,
                        marginBottom: 10,
                        lineHeight: 1.4,
                      }}
                    >
                      {s3.verdict_reason}
                    </div>
                  ) : null}

                  {/* 土地値・積算情報 */}
                  {landInfo.hasData ? (
                    <div
                      style={{
                        fontSize: "var(--deals-sub)",
                        marginBottom: 8,
                        background: "var(--card-soft)",
                        padding: "6px 8px",
                        borderRadius: 4,
                        border: "1px solid var(--line)",
                      }}
                    >
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                        <span style={{ color: "var(--muted)" }}>
                          <strong style={{ color: "var(--ink)" }}>土地値: </strong>
                          <span style={{ fontWeight: 800, color: landInfo.badgeColor }}>
                            {landInfo.ratioStr}
                          </span>
                          {landInfo.appraisalManStr ? ` (積算 ${landInfo.appraisalManStr})` : ""}
                        </span>
                        {landInfo.basisUrl ? (
                          <a
                            href={landInfo.basisUrl}
                            target="_blank"
                            rel="noopener noreferrer"
                            style={{ fontSize: "var(--deals-sub)", color: "var(--accent)", textDecoration: "underline" }}
                          >
                            路線価図 ↗
                          </a>
                        ) : null}
                      </div>
                      <div style={{ fontSize: "var(--deals-sub)", color: "var(--muted)", marginTop: 2 }}>
                        {landInfo.tsuboPriceStr ? <span>{landInfo.tsuboPriceStr}</span> : null}
                        {landInfo.landAreaStr ? <span style={{ marginLeft: 6 }}>/ 地積: {landInfo.landAreaStr}</span> : null}
                      </div>
                    </div>
                  ) : null}

                  {/* 需給・想定家賃 */}
                  <div style={{ fontSize: "var(--deals-sub)", marginBottom: 8 }}>
                    <span style={{ color: "var(--muted)" }}>想定家賃: </span>
                    <strong style={{ color: "var(--ink)" }}>{s3.expected_rent || "—"}</strong>
                  </div>

                  {/* ペルソナ */}
                  {s3.persona?.target_class || s3.s5_persona_line ? (
                    <div style={{ fontSize: "var(--deals-sub)", marginBottom: 8, color: "var(--muted)" }}>
                      <span style={{ color: "var(--muted)" }}>ターゲット: </span>
                      <strong>{s3.persona?.target_class || "ファミリー"}</strong>
                      {s3.persona?.age ? ` (${s3.persona.age})` : ""}
                      {s3.persona?.layout ? ` / ${s3.persona.layout}` : ""}
                      {s3.persona?.parking ? ` / P${s3.persona.parking}` : ""}
                    </div>
                  ) : null}

                  {/* リスク */}
                  {s3.key_risk ? (
                    <div
                      style={{
                        fontSize: "var(--deals-sub)",
                        color: "var(--med)",
                        background: "var(--warn-soft)",
                        padding: "6px 8px",
                        borderRadius: 4,
                        border: "1px solid var(--warn-line)",
                        marginBottom: 10,
                      }}
                    >
                      <strong>⚠️ リスク:</strong> {s3.key_risk}
                    </div>
                  ) : null}

                  {/* ヒアリング確認事項 */}
                  {s3.hearing_questions && s3.hearing_questions.length > 0 ? (
                    <div style={{ marginTop: 8, borderTop: "1px dashed var(--line)", paddingTop: 8 }}>
                      <div
                        style={{
                          fontSize: "var(--deals-sub)",
                          fontWeight: 700,
                          color: "var(--info)",
                          marginBottom: 4,
                          display: "flex",
                          justifyContent: "space-between",
                          alignItems: "center",
                        }}
                      >
                        <span>📋 神大家さん運営・仲介への確認事項 ({s3.hearing_questions.length}件)</span>
                        <button
                          type="button"
                          onClick={() => copyText(s3.hearing_questions!.join("\n"), `${d.title}の質問`)}
                          style={{
                            fontSize: "var(--deals-sub)",
                            padding: "1px 6px",
                            background: "var(--plum-soft)",
                            color: "var(--plum)",
                            border: "1px solid var(--plum-line)",
                            borderRadius: 4,
                            cursor: "pointer",
                          }}
                        >
                          コピー
                        </button>
                      </div>
                      <ul style={{ margin: 0, paddingLeft: 16, fontSize: "var(--deals-sub)", color: "var(--muted)" }}>
                        {s3.hearing_questions.slice(0, 3).map((q, qIdx) => (
                          <li key={qIdx} style={{ marginBottom: 2 }}>
                            {q}
                          </li>
                        ))}
                        {s3.hearing_questions.length > 3 ? (
                          <li style={{ color: "var(--muted)", listStyle: "none" }}>
                            …他 {s3.hearing_questions.length - 3} 件
                          </li>
                        ) : null}
                      </ul>
                    </div>
                  ) : null}
                </div>

                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    flexWrap: "wrap",
                    gap: 8,
                    marginTop: 12,
                    paddingTop: 8,
                    borderTop: "1px solid var(--line)",
                  }}
                >
                  <div style={{ display: "flex", gap: 8, whiteSpace: "nowrap" }}>
                    {s3.portal_url ? (
                      <a
                        href={s3.portal_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        style={{ fontSize: "var(--deals-sub)", color: "var(--accent)", textDecoration: "underline" }}
                      >
                        ポータル ↗
                      </a>
                    ) : null}
                    {obsidianUri ? (
                      <a
                        href={obsidianUri}
                        style={{
                          fontSize: "var(--deals-sub)",
                          color: "var(--plum)",
                          background: "var(--plum-soft)",
                          padding: "1px 6px",
                          borderRadius: 4,
                          textDecoration: "none",
                          border: "1px solid var(--plum-line)",
                        }}
                      >
                        Obsidian
                      </a>
                    ) : null}
                  </div>
                  <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                    <button
                      type="button"
                      disabled={formDraftBusyId === d.id}
                      onClick={() =>
                        onOpsFormFill(d.id, String(d.title || "物件"))
                      }
                      style={{
                        fontSize: "var(--deals-sub)",
                        padding: "3px 10px",
                        background: formDraftBusyId === d.id ? "var(--accent)" : "var(--accent)",
                        color: "#fff",
                        border: "none",
                        borderRadius: 4,
                        cursor: formDraftBusyId === d.id ? "wait" : "pointer",
                      }}
                    >
                      {formDraftBusyId === d.id ? "…" : "運営フォームへ転記"}
                    </button>
                    <button
                      type="button"
                      disabled={formDraftBusyId === d.id}
                      onClick={() =>
                        onOpsFormDraft(d.id, String(d.title || "物件"))
                      }
                      style={{
                        fontSize: "var(--deals-sub)",
                        padding: "2px 8px",
                        background: "var(--card)",
                        color: "var(--info)",
                        border: "1px solid var(--info-line)",
                        borderRadius: 4,
                        cursor: formDraftBusyId === d.id ? "wait" : "pointer",
                      }}
                    >
                      下書き再生成
                    </button>
                    <Link href={getDealHref(d.id)} className="btn" style={{ fontSize: "var(--deals-sub)", padding: "3px 12px" }}>
                      詳細開く
                    </Link>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* 質問展開モーダル/アコーディオン (横並び一覧時) */}
      {viewMode === "table" && expandedQuestionsDealId ? (
        <div
          style={{
            marginTop: 12,
            padding: 12,
            background: "var(--card)",
            border: "1px solid var(--info-line)",
            borderRadius: 6,
            boxShadow: "0 2px 8px rgba(0,0,0,0.06)",
          }}
        >
          {(() => {
            const currentDeal = deals.find((d) => d.id === expandedQuestionsDealId);
            if (!currentDeal) return null;
            const currentIdx = deals.findIndex((d) => d.id === expandedQuestionsDealId);
            const serialNo = currentIdx >= 0 ? currentIdx + 1 : null;
            const sj = (currentDeal.summary_json as Record<string, unknown>) || {};
            const s3 = (sj.s3_investigation as S3InvestigationData) || {};
            const questions = s3.hearing_questions || [];

            return (
              <div>
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    borderBottom: "1px solid var(--line)",
                    paddingBottom: 6,
                    marginBottom: 8,
                  }}
                >
                  <strong style={{ fontSize: 13, color: "var(--ink)" }}>
                    📋 {serialNo ? `[#${serialNo}] ` : ""}{currentDeal.title} — 神大家さん運営・仲介業者へのヒアリング確認事項（{questions.length}件）
                  </strong>
                  <div style={{ display: "flex", gap: 8 }}>
                    <button
                      type="button"
                      onClick={() => copyText(questions.join("\n"), `${currentDeal.title}の質問`)}
                      style={{
                        fontSize: "var(--deals-sub)",
                        background: "var(--ok-soft)",
                        color: "var(--ok)",
                        border: "1px solid var(--ok-line)",
                        borderRadius: 4,
                        padding: "2px 8px",
                        cursor: "pointer",
                        fontWeight: 600,
                      }}
                    >
                      質問を一括コピー
                    </button>
                    <button
                      type="button"
                      onClick={() => setExpandedQuestionsDealId(null)}
                      style={{
                        fontSize: "var(--deals-sub)",
                        background: "var(--card-soft)",
                        color: "var(--muted)",
                        border: "1px solid var(--line)",
                        borderRadius: 4,
                        padding: "2px 8px",
                        cursor: "pointer",
                      }}
                    >
                      閉じる ✕
                    </button>
                  </div>
                </div>
                <ol style={{ margin: 0, paddingLeft: 20, fontSize: "var(--deals-sub)", color: "var(--ink)", lineHeight: 1.6 }}>
                  {questions.map((q, idx) => (
                    <li key={idx} style={{ marginBottom: 4 }}>
                      {q}
                    </li>
                  ))}
                </ol>
              </div>
            );
          })()}
        </div>
      ) : null}
    </div>
  );
}
