"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import DealReviewActions from "@/components/DealReviewActions";
import {
  DEALS_PAGE_SIZE,
  filterDealsByTitle,
  pageForDealId,
  paginateDeals,
} from "@/lib/reDealsListUi";
import { inquiryPhase } from "@/lib/rePipelineUi";
import {
  scoreBandLabel,
  scoreCellStyle,
  type ScoreBand,
} from "@/lib/reDealScoreUi";
import type { InquiryChannel } from "@/lib/reInquiryChannel";
import PropertyNoTags from "@/components/PropertyNoTags";
import { countLabel, tagMatches, type TagView } from "@/lib/propertyNumberTags";

export type DealsListRow = {
  id: string;
  title: string;
  status: string;
  statusLabel: string;
  sourceBadge: string;
  /** 人が読む出所（Grok / メール 等） */
  originChip?: string;
  area: string;
  priceLabel: string;
  grokLine: string;
  inquiryStatus: string;
  activityLine: string;
  scoreLabel: string;
  scoreBand: ScoreBand;
  hitsPreview: string;
  /** 進行中（詳細〜内見） */
  inProgress: boolean;
  /** 買い進め（買付・融資） */
  buyPush: boolean;
  /** @deprecated inProgress || buyPush */
  pursuing: boolean;
  highlighted: boolean;
  /** 物件の番号の札（サーバーで作る。ミッション013） */
  numbers?: TagView;
  badges: string[];
  openHref: string;
  review: {
    gmailId: string | null;
    gmailUrl: string | null;
    gmailReadAt: string | null;
    fromRaw: string | null;
    inquiryReady: boolean;
    inquiryHasTo: boolean;
    inquiryBadges: string[];
    inquiryChannel: InquiryChannel | null;
  };
};

function inquiryChipStyle(status: string): Record<string, string | number> {
  const base = {
    display: "inline-block",
    padding: "2px 8px",
    borderRadius: 4,
    fontSize: "var(--deals-sub)",
    fontWeight: 600,
    border: "1px solid var(--border)",
  };
  if (status === "has_reply")
    return { ...base, background: "var(--ok-soft)", borderColor: "var(--ok-line)" };
  if (
    status === "awaiting_reply" ||
    status === "sent" ||
    status === "sending" ||
    status === "awaiting_grok"
  )
    return { ...base, background: "var(--info-soft)", borderColor: "var(--info-line)" };
  if (status === "awaiting_first_inquiry")
    return { ...base, background: "var(--info-soft)", borderColor: "var(--info-line)", color: "var(--info)" };
  return {
    ...base,
    background: "var(--warn-soft)",
    borderColor: "var(--warn-line)",
    color: "var(--med)",
  };
}

function ScoreCell({
  row,
  showPursue,
}: {
  row: DealsListRow;
  showPursue?: boolean;
}) {
  return (
    <td>
      <div style={scoreCellStyle(row.scoreBand)}>
        {row.scoreLabel}
        {row.scoreBand !== "none" ? (
          <span className="meta" style={{ marginLeft: 6 }}>
            {scoreBandLabel(row.scoreBand)}
          </span>
        ) : null}
      </div>
      {row.hitsPreview ? (
        <div className="meta" style={{ fontSize: "var(--deals-sub)" }}>
          {row.hitsPreview}
        </div>
      ) : null}
      {showPursue && row.buyPush ? (
        <div className="meta" style={{ color: "var(--ok)", fontSize: "var(--deals-sub)" }}>
          買い進め中
        </div>
      ) : null}
      {showPursue && row.inProgress && !row.buyPush ? (
        <div className="meta" style={{ color: "var(--info)", fontSize: "var(--deals-sub)" }}>
          進行中
        </div>
      ) : null}
    </td>
  );
}

function TitleCell({ row, showBadges }: { row: DealsListRow; showBadges: boolean }) {
  return (
    <td className="deals-title-cell">
      {row.numbers ? <PropertyNoTags view={row.numbers} /> : null}
      <span className="deals-title-text" title={row.title}>
        {row.title}
      </span>
      {showBadges && row.badges.length > 0 ? (
        <div className="meta">
          {row.badges.map((b) => (
            <span
              key={b}
              style={{
                display: "inline-block",
                marginRight: 4,
                padding: "1px 6px",
                borderRadius: 4,
                fontSize: "var(--deals-sub)",
                background: b === "再検討" ? "var(--warn-soft)" : "var(--info-soft)",
              }}
            >
              {b}
            </span>
          ))}
        </div>
      ) : null}
      <div className="meta">
        {row.originChip ? (
          <span
            style={{
              display: "inline-block",
              marginRight: 6,
              padding: "1px 6px",
              borderRadius: 4,
              fontSize: "var(--deals-sub)",
              background:
                row.originChip === "Grok"
                  ? "var(--plum-soft)"
                  : row.originChip === "メール"
                    ? "var(--info-soft)"
                    : "var(--card-soft)",
            }}
          >
            {row.originChip}
          </span>
        ) : null}
        <span className="meta">{row.sourceBadge}</span>
      </div>
    </td>
  );
}

function OpenCell({ href }: { href: string }) {
  return (
    <td className="deals-col-open">
      <Link href={href} className="btn">
        開く
      </Link>
    </td>
  );
}

export default function DealsListTable({
  variant,
  rows,
  dedupeHiddenCount,
}: {
  variant: "slim" | "full";
  rows: DealsListRow[];
  dedupeHiddenCount: number;
}) {
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(() =>
    pageForDealId(
      rows,
      rows.find((r) => r.highlighted)?.id
    )
  );

  // 件名に加えて、物件の番号（KD-0076）・元の番号（No.336）・行の頭8桁・「保留」でも当てる
  const filtered = useMemo(() => {
    const byTitle = new Set(filterDealsByTitle(rows, query).map((r) => r.id));
    return rows.filter((r) => byTitle.has(r.id) || (r.numbers ? tagMatches(query, r.title, [r.id], r.numbers) : false));
  }, [rows, query]);
  const paged = useMemo(
    () => paginateDeals(filtered, page, DEALS_PAGE_SIZE),
    [filtered, page]
  );

  function onQueryChange(next: string) {
    setQuery(next);
    setPage(1);
  }

  return (
    <div className="card deals-list">
      <header>
        <span className="lvl">Deals</span>
        <strong>
          案件一覧（{rows.length} 件
          {dedupeHiddenCount > 0
            ? ` · 重複 ${dedupeHiddenCount} 件を非表示`
            : ""}
          ）
        </strong>
      </header>
      {rows.length === 0 ? (
        <p className="meta" style={{ marginTop: 8 }}>
          該当案件がありません。「メール候補を更新」で取込してください。
        </p>
      ) : (
        <>
          <div className="deals-list-toolbar">
            <label className="deals-list-search">
              <span className="meta">件名・番号で検索</span>
              <input
                type="search"
                value={query}
                onChange={(e) => onQueryChange(e.target.value)}
                placeholder="件名の一部・KD-0076・No.336"
                aria-label="件名・番号で検索"
              />
            </label>
            <p className="meta" style={{ margin: 0 }}>
              {filtered.length === 0
                ? "該当なし"
                : `${query.trim() ? countLabel(filtered.length, rows.length, true) : countLabel(filtered.length, rows.length, false)} · # ${paged.from}–${paged.to} を表示`}
            </p>
          </div>
          {filtered.length === 0 ? (
            <p className="meta">この件名に一致する案件はありません。</p>
          ) : (
            <>
              <div className="deals-list-scroll">
                <table className="deals-list-table">
                  <thead>
                    {variant === "slim" ? (
                      <tr>
                        <th className="rowno">#</th>
                        <th>物件</th>
                        <th>評価スコア</th>
                        <th>状態</th>
                        <th>エリア</th>
                        <th>価格</th>
                        <th>Grok評価</th>
                        <th>問合せ</th>
                        <th>最終動き</th>
                        <th className="deals-col-actions">操作</th>
                        <th className="deals-col-open">詳細</th>
                      </tr>
                    ) : (
                      <tr>
                        <th className="rowno">#</th>
                        <th>タイトル</th>
                        <th>状態</th>
                        <th>評価スコア</th>
                        <th>エリア</th>
                        <th>価格</th>
                        <th>問合せ</th>
                        <th className="deals-col-actions">操作</th>
                        <th className="deals-col-open">詳細</th>
                      </tr>
                    )}
                  </thead>
                  <tbody>
                    {paged.slice.map((d, i) => {
                      const rowClass = [
                        d.pursuing ? "deals-row-pursue" : "",
                        d.highlighted ? "deals-row-highlight" : "",
                      ]
                        .filter(Boolean)
                        .join(" ");
                      return (
                        <tr
                          key={d.id}
                          id={`deal-${d.id}`}
                          className={rowClass || undefined}
                        >
                          {/* 行の番号（#）。絞り込みの中で1から、2ページ目は前のページの続きから。
                              # の次に物件（番号の札）を置き、iPhone の幅でも最初から見えるようにする */}
                          <td className="rowno">{paged.from + i}</td>
                          {variant === "slim" ? (
                            <>
                              <TitleCell row={d} showBadges />
                              <ScoreCell row={d} showPursue />
                              <td>{d.statusLabel}</td>
                              <td className="meta">{d.area}</td>
                              <td className="meta">{d.priceLabel}</td>
                              <td className="meta deals-clip" title={d.grokLine}>
                                {d.grokLine}
                              </td>
                              <td>
                                <span style={inquiryChipStyle(d.inquiryStatus)}>
                                  {inquiryPhase(d.inquiryStatus).label}
                                </span>
                              </td>
                              <td className="meta deals-clip" title={d.activityLine}>
                                {d.activityLine}
                              </td>
                              <td className="deals-col-actions">
                                <DealReviewActions
                                  dealId={d.id}
                                  status={d.status}
                                  gmailId={d.review.gmailId}
                                  gmailUrl={d.review.gmailUrl}
                                  gmailReadAt={d.review.gmailReadAt}
                                  dealTitle={d.title}
                                  fromRaw={d.review.fromRaw}
                                  inquiryReady={d.review.inquiryReady}
                                  inquiryHasTo={d.review.inquiryHasTo}
                                  inquiryBadges={d.review.inquiryBadges}
                                  inquiryChannel={d.review.inquiryChannel}
                                  openDealHref={d.openHref}
                                  inProgress={d.inProgress}
                                  buyPush={d.buyPush}
                                />
                              </td>
                              <OpenCell href={d.openHref} />
                            </>
                          ) : (
                            <>
                              <TitleCell row={d} showBadges={false} />
                              <td>
                                {d.statusLabel}
                                {d.buyPush ? (
                                  <div
                                    className="meta"
                                    style={{ color: "var(--ok)", fontSize: "var(--deals-sub)" }}
                                  >
                                    買い進め中
                                  </div>
                                ) : null}
                                {d.inProgress && !d.buyPush ? (
                                  <div
                                    className="meta"
                                    style={{ color: "var(--info)", fontSize: "var(--deals-sub)" }}
                                  >
                                    進行中
                                  </div>
                                ) : null}
                              </td>
                              <ScoreCell row={d} />
                              <td className="meta">{d.area}</td>
                              <td className="meta">{d.priceLabel}</td>
                              <td>
                                <span style={inquiryChipStyle(d.inquiryStatus)}>
                                  {inquiryPhase(d.inquiryStatus).label}
                                </span>
                              </td>
                              <td className="deals-col-actions">
                                <DealReviewActions
                                  dealId={d.id}
                                  status={d.status}
                                  gmailId={d.review.gmailId}
                                  gmailUrl={d.review.gmailUrl}
                                  gmailReadAt={d.review.gmailReadAt}
                                  inProgress={d.inProgress}
                                  buyPush={d.buyPush}
                                />
                              </td>
                              <OpenCell href={d.openHref} />
                            </>
                          )}
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
              {paged.pageCount > 1 ? (
                <div className="deals-list-pager">
                  <button
                    type="button"
                    className="btn"
                    disabled={paged.page <= 1}
                    onClick={() => setPage((p) => Math.max(1, p - 1))}
                  >
                    前へ
                  </button>
                  <span className="meta">
                    {paged.page} / {paged.pageCount} ページ
                  </span>
                  <button
                    type="button"
                    className="btn"
                    disabled={paged.page >= paged.pageCount}
                    onClick={() =>
                      setPage((p) => Math.min(paged.pageCount, p + 1))
                    }
                  >
                    次へ
                  </button>
                </div>
              ) : null}
            </>
          )}
        </>
      )}
    </div>
  );
}
