"use client";

import { useCallback, useEffect, useState } from "react";
import DealInquiryActions from "@/components/DealInquiryActions";
import DealProgressPanel from "@/components/DealProgressPanel";
import DealPipelineFieldsPanel from "@/components/DealPipelineFieldsPanel";
import DealStageSelect from "@/components/DealStageSelect";
import DealReviewActions from "@/components/DealReviewActions";
import GrokInvestigateCopy from "@/components/GrokInvestigateCopy";
import HoshitoriRow from "@/components/HoshitoriRow";
import type { StarRow } from "@/lib/hoshitoriSummary";
import PropertyNoTags from "@/components/PropertyNoTags";
import type { TagView } from "@/lib/propertyNumberTags";
import OpsFormDraftPanel, {
  type OpsFormDraftData,
  type OpsFormFillData,
} from "@/components/OpsFormDraftPanel";
import { formatJstDateTime, fmtYen } from "@/lib/format";
import {
  formatMatchScore,
  scoreBand,
  scoreBandLabel,
} from "@/lib/reDealScoreUi";
import {
  isBuyPushDeal,
  isInProgressDeal,
  getOpsConsultBadge,
  type S3InvestigationData,
  type DealAttachmentInfo,
  type YieldDisplayInfo,
  type LandValueDisplayInfo,
  getYieldDisplayInfo,
  getLandValueDisplayInfo,
  getDealAttachments,
} from "@/lib/reDealPursue";
import {
  DEAL_STATUS_LABEL,
  dealGmailUrl,
  dealListingUrl,
  dealOriginLabel,
  dealRecommendedNext,
  dealScoreReasonLine,
  gmailDeepLink,
  grokOneLine,
  inquiryPhase,
} from "@/lib/rePipelineUi";
import { openInGoogleChrome } from "@/lib/openInChrome";
import { getViewing, isViewingBoardDeal } from "@/lib/reDealStages";
import type { InquiryChannel } from "@/lib/reInquiryChannel";

type TimelineItem = {
  kind: "message" | "event";
  occurred_at: string;
  direction?: string;
  event_type?: string;
  subject?: string;
  summary?: string;
  body_text?: string;
  gmail_id?: string | null;
  actor?: string;
};

type DealRow = {
  id: string;
  title: string;
  status: string;
  source: string;
  area?: string | null;
  structure?: string | null;
  price_man?: number | null;
  yield_pct?: number | null;
  match_score?: number | null;
  summary_json?: Record<string, unknown>;
  inquiry_status?: string | null;
  stage?: string | null;
};

type InquiryEval = {
  tier1: boolean;
  tier2: boolean;
  canQuickSend: boolean;
  hasTo: boolean;
  inquiryChannel?: InquiryChannel;
  badges: string[];
  reasons: string[];
};

/** 内見〜引渡しパネルを出す案件（S3済・内見中・買付以降・内見記録あり） */
function showProgressPanel(d: DealRow): boolean {
  if (["viewing", "offer", "loan", "purchased"].includes(d.status)) return true;
  if (isViewingBoardDeal(d)) return true;
  return Boolean(getViewing(d).step);
}

export default function DealDetailDrawer({
  dealId,
  hoshitori,
  numbers,
  onClose,
}: {
  dealId: string;
  hoshitori?: StarRow | null;
  numbers?: TagView | null;
  onClose: () => void;
}) {
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState<string | null>(null);
  const [deal, setDeal] = useState<DealRow | null>(null);
  const [timeline, setTimeline] = useState<TimelineItem[]>([]);
  const [attachCount, setAttachCount] = useState(0);
  const [attachments, setAttachments] = useState<
    {
      id: string;
      filename: string;
      open_url?: string | null;
      kind?: string | null;
    }[]
  >([]);
  const [inquiryEval, setInquiryEval] = useState<InquiryEval | null>(null);
  const [expandedBody, setExpandedBody] = useState<Set<number>>(new Set());

  const load = useCallback(async (opts?: { quiet?: boolean }) => {
    if (!opts?.quiet) setLoading(true);
    setErr(null);
    try {
      const res = await fetch(`/api/re/deals/${dealId}/timeline`);
      const data = await res.json();
      if (!res.ok) {
        setErr(data.error || "読込失敗");
        return;
      }
      setDeal(data.deal);
      setTimeline(data.timeline || []);
      setAttachCount(data.attach_count || 0);
      setAttachments(data.attachments || []);
      setInquiryEval(data.inquiry_eval || null);
    } catch (e) {
      setErr(e instanceof Error ? e.message : "エラー");
    } finally {
      if (!opts?.quiet) setLoading(false);
    }
  }, [dealId]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const sj = (deal?.summary_json || {}) as Record<string, unknown>;
  const grok =
    sj.grok && typeof sj.grok === "object"
      ? (sj.grok as Record<string, unknown>)
      : null;
  const inquiryStatus =
    deal?.inquiry_status ||
    (typeof sj.inquiry_status === "string" ? sj.inquiry_status : "none");
  const originLabel = deal
    ? dealOriginLabel({
        title: deal.title,
        source: deal.source,
        summaryJson: sj,
      })
    : "";
  const nextAction = deal
    ? dealRecommendedNext({
        status: deal.status,
        title: deal.title,
        source: deal.source,
        inquiryStatus,
        summaryJson: sj,
        inquiryEval,
      })
    : null;
  const gmailUrl = dealGmailUrl(sj, deal?.source);
  const listingUrl = dealListingUrl(sj);
  const interestFormUrl =
    typeof sj.interest_form_url === "string" && sj.interest_form_url.trim()
      ? sj.interest_form_url.trim()
      : null;
  const scoreReason = deal
    ? dealScoreReasonLine({
        matchScore: deal.match_score,
        summaryJson: sj,
      })
    : "";
  const gmailReadAt =
    typeof sj.gmail_read_at === "string" ? sj.gmail_read_at : null;
  const opsFormDraft =
    sj.ops_form_draft && typeof sj.ops_form_draft === "object"
      ? (sj.ops_form_draft as OpsFormDraftData)
      : null;
  const opsFormFill =
    sj.ops_form_fill && typeof sj.ops_form_fill === "object"
      ? (sj.ops_form_fill as OpsFormFillData)
      : null;
  const opsConsultBadge = deal
    ? getOpsConsultBadge({
        id: deal.id,
        title: deal.title,
        status: deal.status,
        inquiry_status: deal.inquiry_status,
        summary_json: sj,
      })
    : null;
  const messages = timeline.filter((t) => t.kind === "message");
  const events = timeline.filter((t) => t.kind === "event");

  return (
    <>
      <div
        role="presentation"
        onClick={onClose}
        style={{
          position: "fixed",
          inset: 0,
          background: "rgba(0,0,0,0.35)",
          zIndex: 900,
        }}
      />
      <aside
        aria-label="案件詳細"
        style={{
          position: "fixed",
          top: 0,
          right: 0,
          width: "min(480px, 100vw)",
          height: "100vh",
          overflowY: "auto",
          background: "var(--bg)",
          borderLeft: "1px solid var(--border)",
          zIndex: 901,
          padding: "16px 20px 32px",
          boxShadow: "-4px 0 24px rgba(0,0,0,0.12)",
        }}
      >
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "flex-start",
            gap: 8,
            marginBottom: 12,
          }}
        >
          <div>
            <p className="meta" style={{ margin: 0 }}>
              案件詳細
            </p>
            <div style={{ display: "flex", alignItems: "center", gap: 6, marginTop: 4 }}>
              {sj.s3_investigation ? (
                <span
                  style={{
                    background: "var(--accent-deep)",
                    color: "#fff",
                    fontSize: 11,
                    fontWeight: 700,
                    padding: "2px 6px",
                    borderRadius: 4,
                    whiteSpace: "nowrap",
                  }}
                >
                  詳細調査済
                </span>
              ) : null}
              {opsConsultBadge && opsConsultBadge.stage !== "none" ? (
                <span
                  style={{
                    background: opsConsultBadge.bg,
                    color: opsConsultBadge.color,
                    border: `1px solid ${opsConsultBadge.border}`,
                    fontSize: 11,
                    fontWeight: 700,
                    padding: "2px 6px",
                    borderRadius: 4,
                    whiteSpace: "nowrap",
                  }}
                >
                  {opsConsultBadge.label}
                </span>
              ) : null}
              <h2 style={{ margin: 0, fontSize: "1.1rem" }}>
                {deal?.title || "…"}
              </h2>
            </div>
            {/* 物件の番号・元の番号・状態を1か所で（ミッション013）。番号保留と見送りは別の札 */}
            {numbers ? (
              <PropertyNoTags view={numbers} status={deal ? DEAL_STATUS_LABEL[deal.status] || deal.status : null} />
            ) : null}
            {hoshitori === undefined ? (
              <p className="hs-error" role="alert">
                星取の読み込みに失敗しました（0件ではありません）。時間を置いて開き直しても出る時は、Miss Lemon に知らせてください。
              </p>
            ) : (
              <HoshitoriRow row={hoshitori} />
            )}
            {typeof sj.ops_consult_notion_url === "string" &&
            sj.ops_consult_notion_url ? (
              <p className="meta" style={{ margin: "6px 0 0" }}>
                Notion（購入手前）:{" "}
                <a
                  href={sj.ops_consult_notion_url}
                  target="_blank"
                  rel="noreferrer"
                >
                  行を開く
                </a>
              </p>
            ) : null}
            {typeof sj.ops_consult_reply_summary === "string" &&
            sj.ops_consult_reply_summary ? (
              <p className="meta" style={{ margin: "4px 0 0", whiteSpace: "pre-wrap" }}>
                運営回答: {sj.ops_consult_reply_summary}
              </p>
            ) : null}
          </div>
          <button type="button" className="btn" onClick={onClose}>
            閉じる
          </button>
        </div>

        {loading ? (
          <p className="meta">読込中…</p>
        ) : err ? (
          <p className="meta" style={{ color: "var(--danger)" }}>
            {err}
          </p>
        ) : deal ? (
          <>
            <div
              style={{
                marginBottom: 12,
                padding: "10px 12px",
                borderRadius: 8,
                background: "var(--info-soft)",
                border: "1px solid var(--info-line)",
              }}
            >
              <div style={{ fontSize: 13, fontWeight: 600 }}>
                出所: {originLabel}
              </div>
              {gmailReadAt ? (
                <p className="meta" style={{ margin: "4px 0 0" }}>
                  取込元メールは既読（問合せ送信済みではありません）
                </p>
              ) : null}
              {nextAction ? (
                <div style={{ marginTop: 10 }}>
                  <div className="meta" style={{ marginBottom: 2 }}>
                    いまやること
                  </div>
                  <div style={{ fontSize: 14, fontWeight: 600, lineHeight: 1.4 }}>
                    {nextAction.line}
                  </div>
                  <div className="meta" style={{ marginTop: 4 }}>
                    主操作の目安: {nextAction.primaryCta}
                  </div>
                </div>
              ) : null}
              <div style={{ marginTop: 12 }}>
                <div className="meta" style={{ marginBottom: 6 }}>
                  要約と突き合わせて確認（当面推奨）
                </div>
                <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
                  {gmailUrl ? (
                    <a
                      className="btn"
                      href={gmailUrl}
                      target="_blank"
                      rel="noreferrer"
                      style={{
                        fontWeight: 600,
                        background: "var(--accent)",
                        color: "#fff",
                        borderColor: "var(--info-line)",
                      }}
                    >
                      元メールを開く
                    </a>
                  ) : (
                    <span className="meta">元メールなし</span>
                  )}
                  {interestFormUrl ? (
                    <a
                      className="btn"
                      href={interestFormUrl}
                      target="_blank"
                      rel="noreferrer"
                      style={{
                        fontWeight: 600,
                        background: "var(--accent)",
                        color: "#fff",
                        borderColor: "var(--ok-line)",
                      }}
                    >
                      紹介フォームを開く
                    </a>
                  ) : null}
                  {listingUrl ? (
                    <button
                      type="button"
                      className="btn"
                      style={{
                        fontWeight: 600,
                        background: "var(--accent)",
                        color: "#fff",
                        borderColor: "var(--ok-line)",
                      }}
                      onClick={() => {
                        void openInGoogleChrome(listingUrl);
                      }}
                    >
                      掲載ページを開く（Chrome）
                    </button>
                  ) : (
                    <span className="meta">掲載URLなし</span>
                  )}
                </div>
              </div>
            </div>

            <p className="meta">
              {DEAL_STATUS_LABEL[deal.status] || deal.status}
              {" · "}
              スコア {formatMatchScore(deal.match_score)}
              {(() => {
                const band = scoreBand(deal.match_score);
                return band !== "none" ? (
                  <span className="meta" style={{ marginLeft: 6 }}>
                    （{scoreBandLabel(band)}）
                  </span>
                ) : null;
              })()}
            </p>
            <p className="meta" style={{ marginTop: 2 }}>
              スコア根拠: {scoreReason}
            </p>
            <DealStageSelect
              dealId={deal.id}
              stage={deal.stage}
              onChanged={() => {
                void load({ quiet: true });
              }}
            />
            {showProgressPanel(deal) ? (
              <DealProgressPanel
                deal={deal}
                onChanged={() => {
                  void load({ quiet: true });
                }}
              />
            ) : null}
            <DealPipelineFieldsPanel dealId={deal.id} />
            {(() => {
              const yi = getYieldDisplayInfo(deal);
              const li = getLandValueDisplayInfo(deal);
              return (
                <div style={{ marginTop: 4, marginBottom: 6 }}>
                  <div
                    style={{
                      display: "flex",
                      flexWrap: "wrap",
                      alignItems: "center",
                      gap: 8,
                    }}
                  >
                    <span className="meta" style={{ margin: 0 }}>
                      {deal.area || "—"} / {deal.structure || "—"} /{" "}
                      {deal.price_man != null
                        ? fmtYen(Number(deal.price_man) * 10000)
                        : "—"}
                    </span>
                    <span
                      style={{
                        display: "inline-block",
                        padding: "2px 8px",
                        borderRadius: 4,
                        fontSize: 12,
                        fontWeight: 700,
                        background: yi.badgeBg,
                        color: yi.badgeColor,
                        border: `1px solid ${yi.badgeBorder}`,
                      }}
                    >
                      {yi.label}
                    </span>
                    {yi.monthlyRentStr ? (
                      <span style={{ fontSize: 12, color: "var(--ok)", fontWeight: 600 }}>
                        （{yi.monthlyRentStr}）
                      </span>
                    ) : null}
                    {yi.notes ? (
                      <span className="meta" style={{ fontSize: 11, margin: 0 }}>
                        [{yi.notes}]
                      </span>
                    ) : null}
                  </div>

                  {li.hasData ? (
                    <div
                      style={{
                        display: "flex",
                        alignItems: "center",
                        gap: 8,
                        marginTop: 6,
                        flexWrap: "wrap",
                      }}
                    >
                      <span
                        style={{
                          display: "inline-block",
                          padding: "2px 8px",
                          borderRadius: 4,
                          fontSize: 12,
                          fontWeight: 800,
                          background: li.badgeBg,
                          color: li.badgeColor,
                          border: `1px solid ${li.badgeBorder}`,
                        }}
                        title={li.notes || ""}
                      >
                        {li.badgeLabel}
                      </span>
                      {li.appraisalManStr ? (
                        <span style={{ fontSize: 12, fontWeight: 700, color: "var(--ink)" }}>
                          積算: {li.appraisalManStr}
                        </span>
                      ) : null}
                      {li.tsuboPriceStr ? (
                        <span className="meta" style={{ fontSize: 11, margin: 0 }}>
                          [{li.tsuboPriceStr}]
                        </span>
                      ) : null}
                      {li.landAreaStr ? (
                        <span className="meta" style={{ fontSize: 11, margin: 0 }}>
                          地積: {li.landAreaStr.split("（")[0]}
                        </span>
                      ) : null}
                      {li.basisUrl ? (
                        <a
                          href={li.basisUrl}
                          target="_blank"
                          rel="noreferrer"
                          style={{ fontSize: 11, color: "var(--accent)", textDecoration: "underline" }}
                        >
                          国税庁路線価図 ↗
                        </a>
                      ) : null}
                    </div>
                  ) : null}
                </div>
              );
            })()}

            {(() => {
              const allAtts =
                attachments.length > 0 ? attachments : getDealAttachments(deal);
              if (allAtts.length === 0 && inquiryStatus !== "has_reply") return null;

              return (
                <div
                  className="card"
                  style={{
                    marginTop: 12,
                    padding: 12,
                    background: allAtts.length > 0 ? "var(--ok-soft)" : "var(--card-soft)",
                    border: `1px solid ${allAtts.length > 0 ? "var(--ok-line)" : "var(--line)"}`,
                    boxShadow: "0 2px 8px rgba(0,0,0,0.03)",
                  }}
                >
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      marginBottom: 6,
                    }}
                  >
                    <div>
                      <span
                        style={{
                          background: allAtts.length > 0 ? "var(--accent)" : "var(--muted)",
                          color: "#fff",
                          fontSize: 10,
                          fontWeight: 700,
                          padding: "2px 6px",
                          borderRadius: 3,
                          marginRight: 6,
                        }}
                      >
                        {allAtts.length > 0 ? "返信受領・資料あり" : "返信あり"}
                      </span>
                      <strong style={{ fontSize: 13, color: "var(--ink)" }}>
                        受領資料・マイソクPDF（{allAtts.length}件）
                      </strong>
                    </div>
                    {allAtts.length > 0 ? (
                      <span style={{ fontSize: 11, color: "var(--ok)", fontWeight: 600 }}>
                        Google Drive保管済
                      </span>
                    ) : null}
                  </div>

                  {allAtts.length > 0 ? (
                    <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 6 }}>
                      {allAtts.map((a, i) => {
                        const isMaisoku =
                          a.kind === "mysoku" ||
                          a.kind === "maisoku" ||
                          a.filename.includes("中古戸建") ||
                          a.filename.includes("マイソク") ||
                          a.filename.includes("図面") ||
                          a.filename.includes("概要書");
                        const isContract =
                          a.kind === "contract" || a.filename.includes("契約書");

                        return (
                          <a
                            key={`top-att-${i}`}
                            href={a.open_url || "#"}
                            target="_blank"
                            rel="noopener noreferrer"
                            style={{
                              display: "inline-flex",
                              alignItems: "center",
                              gap: 4,
                              fontSize: 12,
                              fontWeight: isMaisoku || isContract ? 700 : 500,
                              padding: "4px 10px",
                              borderRadius: 5,
                              textDecoration: "none",
                              background: isMaisoku
                                ? "var(--info-soft)"
                                : isContract
                                ? "var(--plum-soft)"
                                : "var(--card)",
                              color: isMaisoku
                                ? "var(--info)"
                                : isContract
                                ? "var(--plum)"
                                : "var(--ink)",
                              border: `1px solid ${
                                isMaisoku
                                  ? "var(--info-line)"
                                  : isContract
                                  ? "var(--plum-line)"
                                  : "var(--line)"
                              }`,
                            }}
                          >
                            <span>{isMaisoku ? "📄" : isContract ? "📑" : "📎"}</span>
                            <span>{a.filename}</span>
                            <span style={{ fontSize: 10 }}>↗</span>
                          </a>
                        );
                      })}
                    </div>
                  ) : (
                    <p className="meta" style={{ margin: "4px 0 0" }}>
                      メール返信を受領していますが、添付資料はまだありません。
                    </p>
                  )}
                </div>
              );
            })()}

            {grok ? (
              <div className="card" style={{ marginTop: 12, padding: 12 }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <strong>Grok 調査</strong>
                  {(() => {
                    const li = getLandValueDisplayInfo(deal);
                    return li.hasData ? (
                      <span
                        style={{
                          fontSize: 11,
                          fontWeight: 800,
                          padding: "2px 8px",
                          borderRadius: 4,
                          background: li.badgeBg,
                          color: li.badgeColor,
                          border: `1px solid ${li.badgeBorder}`,
                        }}
                      >
                        {li.badgeLabel}
                      </span>
                    ) : null;
                  })()}
                </div>
                <p className="meta" style={{ marginTop: 6 }}>
                  {grokOneLine(grok)}
                </p>

                {(() => {
                  const li = getLandValueDisplayInfo(deal);
                  if (!li.hasData) return null;
                  return (
                    <div
                      style={{
                        marginTop: 10,
                        padding: "8px 10px",
                        borderRadius: 6,
                        background: "var(--card-soft)",
                        border: "1px solid var(--line)",
                        fontSize: 12,
                      }}
                    >
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                        <strong style={{ color: "var(--ink)" }}>
                          📊 土地値積算 ({li.method || "路線価"}):{" "}
                          <span style={{ color: li.badgeColor, fontSize: 13, fontWeight: 800 }}>
                            {li.ratioStr}
                          </span>
                        </strong>
                        {li.basisUrl ? (
                          <a
                            href={li.basisUrl}
                            target="_blank"
                            rel="noreferrer"
                            style={{ fontSize: 11, color: "var(--accent)", textDecoration: "underline" }}
                          >
                            国税庁 路線価図 ↗
                          </a>
                        ) : null}
                      </div>
                      <div
                        style={{
                          display: "grid",
                          gridTemplateColumns: "repeat(auto-fit, minmax(140px, 1fr))",
                          gap: 6,
                          marginTop: 6,
                          color: "var(--muted)",
                        }}
                      >
                        {li.appraisalManStr ? (
                          <div>
                            積算額: <strong style={{ color: "var(--ink)" }}>{li.appraisalManStr}</strong>
                          </div>
                        ) : null}
                        {li.tsuboPriceStr ? (
                          <div>
                            坪単価: <strong style={{ color: "var(--ink)" }}>{li.tsuboPriceStr}</strong>
                          </div>
                        ) : null}
                        {li.landAreaStr ? (
                          <div>
                            地積: <strong style={{ color: "var(--ink)" }}>{li.landAreaStr}</strong>
                          </div>
                        ) : null}
                      </div>
                    </div>
                  );
                })()}
                {typeof grok.population_table === "string" &&
                grok.population_table ? (
                  <p className="meta" style={{ marginTop: 4 }}>
                    人口動態: {String(grok.population_table).slice(0, 200)}
                  </p>
                ) : null}
                <details style={{ marginTop: 8 }}>
                  <summary className="meta">全文</summary>
                  <pre
                    className="meta"
                    style={{
                      whiteSpace: "pre-wrap",
                      fontSize: 12,
                      marginTop: 8,
                    }}
                  >
                    {JSON.stringify(grok, null, 2)}
                  </pre>
                </details>
              </div>
            ) : null}

            {inquiryStatus === "has_reply" ? (
              <div
                className="card"
                style={{
                  marginTop: 12,
                  padding: 12,
                  background: "var(--ok-soft)",
                  border: "1px solid var(--ok-line)",
                }}
              >
                <strong>返信あり — 次の一手</strong>
                <ol
                  className="meta"
                  style={{ paddingLeft: 18, marginTop: 8, marginBottom: 8 }}
                >
                  <li>メール返信・添付 PDF を確認</li>
                  <li>下の運営相談フォームで下書き確認 → 転記</li>
                  <li>神大家個人 Drive に物件フォルダ＋写真</li>
                  <li>ブラウザで最終確認して送信</li>
                  <li>809 運営回答 → 内見判断</li>
                </ol>
              </div>
            ) : null}

            <OpsFormDraftPanel
              dealId={dealId}
              draft={opsFormDraft}
              fill={opsFormFill}
              consult={
                opsConsultBadge
                  ? {
                      stage: opsConsultBadge.stage,
                      label: opsConsultBadge.label,
                      submittedAt: opsConsultBadge.submittedAt ?? null,
                    }
                  : null
              }
              onQueued={() => {
                /* Mac job 完了後に再読込想定。即時はメッセージのみ */
              }}
            />

            {(() => {
              const s3 = (sj.s3_investigation as S3InvestigationData) || null;
              if (!s3 || typeof s3 !== "object") return null;

              const v = (s3.verdict || "").toLowerCase();
              const vColor =
                v === "go"
                  ? { bg: "var(--ok-soft)", border: "var(--ok-line)", text: "var(--ok)", label: "GO (推進)" }
                  : v === "hold"
                  ? { bg: "var(--warn-soft)", border: "var(--warn-line)", text: "var(--med)", label: "HOLD (保留・要確認)" }
                  : { bg: "var(--bad-soft)", border: "var(--bad-line)", text: "var(--high)", label: "PASS (見送り)" };

              const obsidianFile = s3.filename || "";
              const obsidianUri = obsidianFile
                ? `obsidian://open?vault=500_Obsidian_r1&file=${encodeURIComponent(
                    `01_Journaling/☆Real_Estate_Pick/${obsidianFile.replace(/\.md$/, "")}`
                  )}`
                : null;

              return (
                <div
                  className="card"
                  style={{
                    marginTop: 12,
                    padding: 14,
                    borderColor: "var(--info-line)",
                    background: "var(--card-soft)",
                    borderWidth: 2,
                  }}
                >
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      borderBottom: "1px solid var(--info-line)",
                      paddingBottom: 8,
                      marginBottom: 10,
                    }}
                  >
                    <div>
                      <span
                        style={{
                          background: "var(--accent)",
                          color: "#fff",
                          fontSize: 10,
                          fontWeight: 700,
                          padding: "2px 6px",
                          borderRadius: 3,
                          marginRight: 6,
                        }}
                      >
                        Grok S3×S5
                      </span>
                      <strong style={{ fontSize: 14, color: "var(--ink)" }}>
                        Obsidian詳細調査レポート
                      </strong>
                    </div>
                    <span
                      style={{
                        padding: "2px 8px",
                        borderRadius: 4,
                        fontSize: 11,
                        fontWeight: 700,
                        background: vColor.bg,
                        color: vColor.text,
                        border: `1px solid ${vColor.border}`,
                      }}
                    >
                      {vColor.label}
                    </span>
                  </div>

                  {s3.verdict_reason ? (
                    <div
                      style={{
                        fontSize: 12,
                        color: "var(--ink)",
                        background: "var(--card)",
                        borderLeft: `3px solid ${vColor.border}`,
                        padding: "6px 8px",
                        marginBottom: 10,
                        lineHeight: 1.4,
                      }}
                    >
                      {s3.verdict_reason}
                    </div>
                  ) : null}

                  <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10, fontSize: 12, marginBottom: 10 }}>
                    <div style={{ background: "var(--card)", padding: 8, borderRadius: 4, border: "1px solid var(--line)" }}>
                      <div style={{ color: "var(--muted)", fontSize: 11 }}>想定家賃 (需給三次)</div>
                      <div style={{ fontWeight: 700, color: "var(--ink)", marginTop: 2 }}>
                        {s3.expected_rent || "—"}
                      </div>
                    </div>
                    <div style={{ background: "var(--card)", padding: 8, borderRadius: 4, border: "1px solid var(--line)" }}>
                      <div style={{ color: "var(--muted)", fontSize: 11 }}>ターゲット層 (ペルソナ)</div>
                      <div style={{ fontWeight: 600, color: "var(--ink)", marginTop: 2 }}>
                        {s3.persona?.target_class || "—"}
                        {s3.persona?.layout ? ` (${s3.persona.layout})` : ""}
                      </div>
                    </div>
                  </div>

                  {s3.key_risk ? (
                    <div
                      style={{
                        fontSize: 11,
                        color: "var(--med)",
                        background: "var(--warn-soft)",
                        padding: "6px 8px",
                        borderRadius: 4,
                        marginBottom: 10,
                      }}
                    >
                      ⚠️ <strong>本線リスク:</strong> {s3.key_risk}
                    </div>
                  ) : null}

                  {s3.hearing_questions && s3.hearing_questions.length > 0 ? (
                    <div
                      style={{
                        fontSize: 12,
                        background: "var(--card)",
                        padding: "8px 10px",
                        borderRadius: 4,
                        border: "1px solid var(--info-line)",
                        marginBottom: 10,
                      }}
                    >
                      <div style={{ fontWeight: 600, color: "var(--info)", marginBottom: 6 }}>
                        📋 内見・業者・神大家さん運営相談ヒアリング項目（{s3.hearing_questions.length}件）:
                      </div>
                      <ol style={{ margin: 0, paddingLeft: 18, color: "var(--ink)", lineHeight: 1.5 }}>
                        {s3.hearing_questions.map((q, idx) => (
                          <li key={idx} style={{ marginBottom: 4 }}>
                            {q}
                          </li>
                        ))}
                      </ol>
                    </div>
                  ) : null}

                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", fontSize: 11 }}>
                    <span style={{ color: "var(--muted)" }}>
                      {s3.filename || "S3レポート"}
                    </span>
                    <div style={{ display: "flex", gap: 8 }}>
                      {obsidianUri ? (
                        <a
                          href={obsidianUri}
                          style={{
                            color: "var(--plum)",
                            textDecoration: "underline",
                            fontWeight: 600,
                          }}
                        >
                          📓 Obsidianアプリで開く ↗
                        </a>
                      ) : null}
                      {s3.portal_url ? (
                        <a
                          href={s3.portal_url}
                          target="_blank"
                          rel="noopener noreferrer"
                          style={{
                            color: "var(--accent)",
                            textDecoration: "underline",
                          }}
                        >
                          ポータル掲載 ↗
                        </a>
                      ) : null}
                    </div>
                  </div>
                </div>
              );
            })()}

            <div className="card" style={{ marginTop: 12, padding: 12 }}>
              <strong>メールタイムライン</strong>
              {messages.length === 0 ? (
                <p className="meta" style={{ marginTop: 8 }}>
                  まだメッセージがありません
                </p>
              ) : (
                <ul
                  className="meta"
                  style={{ paddingLeft: 0, listStyle: "none", marginTop: 8 }}
                >
                  {messages.map((m, i) => {
                    const expanded = expandedBody.has(i);
                    const body = m.body_text || "";
                    const preview = body.slice(0, 500);
                    return (
                      <li
                        key={`m-${i}`}
                        style={{
                          marginBottom: 12,
                          paddingBottom: 12,
                          borderBottom: "1px solid var(--border)",
                        }}
                      >
                        <div>
                          {m.direction === "inbound" ? "← 返信" : "→ 送信"}{" "}
                          {formatJstDateTime(m.occurred_at)}
                        </div>
                        <div>{m.subject || "(無題)"}</div>
                        <div style={{ marginTop: 4 }}>
                          {expanded ? body : preview}
                          {body.length > 500 ? (
                            <button
                              type="button"
                              className="btn"
                              style={{
                                fontSize: 11,
                                padding: "2px 6px",
                                marginLeft: 6,
                              }}
                              onClick={() => {
                                const next = new Set(expandedBody);
                                if (expanded) next.delete(i);
                                else next.add(i);
                                setExpandedBody(next);
                              }}
                            >
                              {expanded ? "折りたたむ" : "全文"}
                            </button>
                          ) : null}
                        </div>
                        {m.gmail_id ? (
                          <a
                            href={gmailDeepLink(
                              m.gmail_id,
                              typeof sj.account === "string"
                                ? sj.account
                                : deal?.source
                            )}
                            target="_blank"
                            rel="noreferrer"
                          >
                            Gmail ↗
                          </a>
                        ) : null}
                      </li>
                    );
                  })}
                </ul>
              )}
            </div>

            {attachCount > 0 ? (
              <div className="card" style={{ marginTop: 12, padding: 12 }}>
                <strong>証憑・添付（{attachCount}）</strong>
                <ul className="meta" style={{ paddingLeft: 18, marginTop: 8 }}>
                  {attachments.map((a) => (
                    <li key={a.id}>
                      {a.open_url ? (
                        <a href={a.open_url} target="_blank" rel="noreferrer">
                          {a.filename}
                        </a>
                      ) : (
                        a.filename
                      )}
                      {a.kind ? ` · ${a.kind}` : ""}
                    </li>
                  ))}
                </ul>
                <p className="meta" style={{ marginTop: 6 }}>
                  実体は Drive/OneDrive 証憑フォルダ（Supabase にはバイナリなし）
                </p>
              </div>
            ) : null}

            <div className="card" style={{ marginTop: 12, padding: 12 }}>
              <strong>判断履歴</strong>
              {events.length === 0 ? (
                <p className="meta" style={{ marginTop: 8 }}>
                  以降の操作から記録されます
                </p>
              ) : (
                <ul className="meta" style={{ paddingLeft: 18, marginTop: 8 }}>
                  {events.map((e, i) => (
                    <li key={`e-${i}`}>
                      {formatJstDateTime(e.occurred_at)}{" "}
                      · {e.summary || e.event_type}
                      {e.actor ? ` (${e.actor})` : ""}
                    </li>
                  ))}
                </ul>
              )}
            </div>

            <div className="card" style={{ marginTop: 12, padding: 12 }}>
              {inquiryEval?.tier1 ? (
                <div
                  style={{
                    marginBottom: 10,
                    padding: "8px 10px",
                    borderRadius: 6,
                    background: "var(--info-soft)",
                    fontSize: 13,
                  }}
                >
                  <strong>問合せ候補（Tier1）</strong>
                  {inquiryEval.badges.length > 0 ? (
                    <span className="meta" style={{ marginLeft: 8 }}>
                      {inquiryEval.badges.join(" · ")}
                    </span>
                  ) : null}
                  {inquiryEval.tier2 ? (
                    <div className="meta" style={{ marginTop: 4 }}>
                      日次キュー（Tier2）対象 — 朝 digest で確認
                    </div>
                  ) : null}
                </div>
              ) : null}
              <strong>
                第一問合せ — {inquiryPhase(inquiryStatus).label}
              </strong>
              {nextAction &&
              (nextAction.code === "triage" ||
                nextAction.code === "hz_research") ? (
                <p className="meta" style={{ marginTop: 6 }}>
                  下の問合せ／Grok依頼は任意（推奨は上の「いまやること」）
                </p>
              ) : null}
              <div style={{ marginTop: 8 }}>
                <DealReviewActions
                  dealId={deal.id}
                  status={deal.status}
                  gmailId={
                    typeof sj.gmail_id === "string" ? sj.gmail_id : null
                  }
                  gmailUrl={gmailUrl}
                  gmailReadAt={gmailReadAt}
                  dealTitle={deal.title}
                  fromRaw={typeof sj.from === "string" ? sj.from : null}
                  inquiryReady={inquiryEval?.tier1}
                  inquiryHasTo={inquiryEval?.hasTo}
                  inquiryBadges={inquiryEval?.badges}
                  inquiryChannel={inquiryEval?.inquiryChannel}
                  inProgress={isInProgressDeal({
                    id: deal.id,
                    title: deal.title,
                    status: deal.status,
                    source: deal.source,
                    inquiry_status: inquiryStatus,
                    summary_json: sj,
                  })}
                  buyPush={isBuyPushDeal({
                    id: deal.id,
                    title: deal.title,
                    status: deal.status,
                    source: deal.source,
                    inquiry_status: inquiryStatus,
                    summary_json: sj,
                  })}
                  onInquiryChanged={() => {
                    void load({ quiet: true });
                  }}
                />
              </div>
              {(deal.status === "info" || deal.status === "viewing") ? (
                <GrokInvestigateCopy
                  dealId={deal.id}
                  title={deal.title}
                  area={deal.area}
                  priceMan={
                    deal.price_man != null ? Number(deal.price_man) : null
                  }
                  summaryJson={sj}
                  alreadyGrok={deal.source === "mail_grok"}
                />
              ) : null}
              <DealInquiryActions
                dealId={deal.id}
                title={deal.title}
                fromRaw={typeof sj.from === "string" ? sj.from : null}
                inquiryStatus={inquiryStatus}
                messages={messages.map((m) => ({
                  direction: m.direction,
                  subject: m.subject,
                  from_email: undefined,
                  occurred_at: m.occurred_at,
                  body_text: m.body_text,
                }))}
                autoPassPendingRead={Boolean(sj.auto_pass_pending_read)}
                autoPassReason={
                  typeof sj.auto_pass_reason === "string"
                    ? sj.auto_pass_reason
                    : null
                }
                onInquiryChanged={() => {
                  void load({ quiet: true });
                }}
              />
            </div>
          </>
        ) : null}
      </aside>
    </>
  );
}
