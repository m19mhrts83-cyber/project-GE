import Link from "next/link";
import { notFound } from "next/navigation";
import Shell from "@/components/Shell";
import DraftWorkbench from "@/components/DraftWorkbench";
import FolderLinks from "@/components/FolderLinks";
import MailBodyView from "@/components/MailBodyView";
import MailTaskHandoff from "@/components/MailTaskHandoff";
import TriageStatusActions from "@/components/TriageStatusActions";
import VendorReplyJudgmentButtons from "@/components/VendorReplyJudgmentButtons";
import CommTimeline from "@/components/CommTimeline";
import { loadVendorThread } from "@/lib/vendorThreadServer";
import { parseVendorJudgment } from "@/lib/vendorJudgment";
import { ensureMailJa } from "@/app/actions/triage";
import { gmailSendConfigured } from "@/lib/gmail/sendFromEnv";
import { fetchMailVisuals } from "@/lib/gmail/fetchMessageParts";
import { accountBadge, mailboxAccount } from "@/lib/mailbox";
import {
  getFolderLinksMany,
  partnerFolderKey,
} from "@/lib/folderLinks";
import { resolvePartnerToEmail } from "@/lib/partnerContacts";
import {
  LEVEL_LABEL,
  laneHref,
  laneLabel,
  mailPriorityToLevel,
} from "@/lib/homeLevels";
import {
  STATUS_LABEL,
  needsReview,
  needsReviewLabel,
  reviewCaution,
  type TriageStatus,
} from "@/lib/triageStatus";
import { createClient } from "@/lib/supabase/server";

/** Cursor Cloud Agent 見直しの待ち時間用 */
export const maxDuration = 120;

export default async function MailDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  const supabase = await createClient();
  const { data: it } = await supabase
    .from("triage_items")
    .select("*")
    .eq("id", id)
    .maybeSingle();

  if (!it) notFound();

  const ja = await ensureMailJa(it.id);
  const payload =
    it.payload && typeof it.payload === "object"
      ? (it.payload as Record<string, unknown>)
      : {};
  const bodyJa =
    ja.bodyJa || (typeof payload.body_ja === "string" ? payload.body_ja : "");
  const subjectJa =
    ja.subjectJa ||
    (typeof payload.subject_ja === "string" ? payload.subject_ja : "");
  const draftJa =
    ja.draftJa || (typeof payload.draft_ja === "string" ? payload.draft_ja : "");

  const visuals = await fetchMailVisuals({
    triageId: it.id,
    gmailMessageId: it.gmail_message_id,
    account: mailboxAccount(it),
  });

  const level = mailPriorityToLevel(it.priority);
  const body = (it.original_body || "").trim();
  const lanePath = laneHref(it.lane);
  const path = `/mail/${it.id}`;
  const gmailReady = gmailSendConfigured(it.account);
  const st = it.status as TriageStatus;
  const resolved = resolvePartnerToEmail({
    fromEmail: it.from_email,
    partner: it.partner,
    folder: it.folder,
    payload,
  });
  const isVendorReply = Boolean(payload.re_vendor_reply);
  const vendorId =
    typeof payload.vendor_id === "string" ? payload.vendor_id : null;
  const vendorJudgment = parseVendorJudgment(payload.vendor_judgment);
  const snoozeUntil =
    typeof payload.snooze_until === "string" ? payload.snooze_until : null;
  // 業者返信: この業者との過去のやり取り（パートナーのやり取り画面と同じスレッド表示）
  const vendorThread = isVendorReply ? await loadVendorThread(it.from_email) : null;
  const vendorThreadMeta =
    payload.vendor_thread && typeof payload.vendor_thread === "object"
      ? (payload.vendor_thread as Record<string, unknown>)
      : null;
  const folderLinks = getFolderLinksMany([
    partnerFolderKey(it.folder, it.partner),
  ]);

  return (
    <Shell active="/">
      <p className="home-crumb">
        <Link href="/">← ホーム</Link>
        {" · "}
        <Link href={lanePath}>{laneLabel(it.lane)}</Link>
      </p>
      <article className={`card level-${level}`}>
        <header>
          <span className="lvl">{LEVEL_LABEL[level]}</span>
          {accountBadge(it.account) ? (
            <span className="status-badge" style={{ marginLeft: 4 }}>
              {accountBadge(it.account)}
            </span>
          ) : null}
          <span className={`status-badge status-${st}`}>
            {STATUS_LABEL[st] || st}
          </span>
          {st === "sent" ? (
            <span className="status-badge status-sent" style={{ marginLeft: 4 }}>
              送りました
            </span>
          ) : null}
          {needsReview(payload) ? (
            <span
              className="status-badge status-needs-review"
              style={{ marginLeft: 4 }}
            >
              {needsReviewLabel(payload)}
            </span>
          ) : null}
          {reviewCaution(payload) ? (
            <p className="meta" style={{ flexBasis: "100%", margin: "4px 0" }}>
              ⚠ {reviewCaution(payload)}
            </p>
          ) : null}
          <strong>{it.partner || it.from_email || "—"}</strong>
          <span className="meta">
            {laneLabel(it.lane)}
            {it.folder ? ` · ${it.folder}` : ""}
            {it.received_at ? ` · ${it.received_at}` : ""}
          </span>
          {isVendorReply ? (
            <VendorReplyJudgmentButtons
              id={it.id}
              path={path}
              vendorId={vendorId}
              judgment={vendorJudgment}
            />
          ) : (
            <TriageStatusActions
              id={it.id}
              status={it.status}
              path={path}
              snoozeUntil={snoozeUntil}
            />
          )}
        </header>
        <FolderLinks links={folderLinks} />
        <h1 style={{ fontSize: "1.25rem", margin: "10px 0 8px" }}>
          {subjectJa || it.subject || "（件名なし）"}
        </h1>
        {subjectJa && it.subject && subjectJa !== it.subject ? (
          <p className="meta">原文件名: {it.subject}</p>
        ) : null}
        {it.from_email ? (
          <p className="meta">From: {it.from_email}</p>
        ) : null}
        {isVendorReply ? (
          <p className="meta">
            地場業者返信（milestone）
            {vendorId ? ` · ${vendorId}` : ""}
            {payload.has_property_signal ? " · 物件シグナルあり → property_mail_match 併走" : ""}
          </p>
        ) : null}
        {it.summary ? (
          <p className="sum">
            <span className="sum-label">要点</span>
            {it.summary}
          </p>
        ) : null}
        <h2 style={{ fontSize: "1rem", marginTop: 16 }}>本文</h2>
        <MailBodyView
          triageId={it.id}
          body={body}
          bodyJa={bodyJa}
          html={visuals.html}
          images={visuals.images}
          files={visuals.files}
          visualsError={visuals.error}
        />
        {!(it.draft_text || "").trim() ? (
          <p className="meta" style={{ marginTop: 16 }}>
            夜間バッチは下書きを作りません。上のステータス操作が主。必要なときだけ下を開いて手書き。
          </p>
        ) : null}
        {(it.draft_text || "").trim() ? (
          <>
            <h2 style={{ fontSize: "1rem", marginTop: 16 }}>返信下書き</h2>
            <DraftWorkbench
                        key={it.id}
              id={it.id}
              path={path}
              subject={it.subject}
              toEmail={it.from_email}
              partner={it.partner}
              folder={it.folder}
              lane={it.lane}
              originalBody={it.original_body}
              draftText={it.draft_text}
              draftJa={draftJa}
              payload={it.payload}
              status={it.status}
              gmailReady={gmailReady}
              resolvedTo={resolved.to}
              toSource={resolved.source}
            />
          </>
        ) : (
          <details style={{ marginTop: 12 }}>
            <summary
              className="meta"
              style={{ cursor: "pointer", userSelect: "none" }}
            >
              手動で返信下書きを書く（任意）
            </summary>
            <DraftWorkbench
                        key={it.id}
              id={it.id}
              path={path}
              subject={it.subject}
              toEmail={it.from_email}
              partner={it.partner}
              folder={it.folder}
              lane={it.lane}
              originalBody={it.original_body}
              draftText={it.draft_text}
              draftJa={draftJa}
              payload={it.payload}
              status={it.status}
              gmailReady={gmailReady}
              resolvedTo={resolved.to}
              toSource={resolved.source}
            />
          </details>
        )}
        {vendorThread ? (
          <section style={{ marginTop: 20 }} aria-label="この業者とのやり取り">
            <h2 style={{ fontSize: "1rem" }}>この業者とのやり取り（スレッド）</h2>
            {vendorThread.shared ? null : (
              <p className="sub">
                直近 {vendorThread.items.length} 件（新しい順・メルマガと過去メールの引用は省略）。松野さんの返信{" "}
                {vendorThread.myReplies} 回
                {typeof vendorThreadMeta?.folder === "string" && vendorThreadMeta.folder
                  ? `。全文の正本は OneDrive の 26_パートナー社への相談/${vendorThreadMeta.folder}/5.やり取り.md です。`
                  : typeof vendorThreadMeta?.threshold === "number"
                    ? `（${vendorThreadMeta.threshold} 回で OneDrive にやり取りフォルダを作ります）。`
                    : "。"}
              </p>
            )}
            {vendorThread.notice ? <p className="meta">{vendorThread.notice}</p> : null}
            {vendorThread.shared ? null : vendorThread.items.length === 0 ? (
              <p className="empty">やり取りはまだありません。</p>
            ) : (
              <CommTimeline items={vendorThread.items} />
            )}
          </section>
        ) : null}
        <MailTaskHandoff id={it.id} path={path} payload={it.payload} />
      </article>
    </Shell>
  );
}
