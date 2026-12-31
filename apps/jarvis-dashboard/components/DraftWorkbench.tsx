"use client";

import { useEffect, useMemo, useRef, useState, useTransition } from "react";
import { useRouter } from "next/navigation";
import {
  getCursorReviseStatus,
  reviseTriageDraft,
  saveTriageDraft,
  sendTriageAfterConfirm,
  type CursorReviseState,
  type ReviseEngine,
} from "@/app/actions/triage";
import { researchWithTavily } from "@/app/actions/tavilyResearch";
import { useToast } from "@/components/Toast";

import { partnerDraftJob } from "@/app/actions/partnerDraft";
import { preservePartnerDraft, shouldStartPartnerDraft } from "@/lib/partnerDraftState";
import { isCourtesyOnly } from "@/lib/courtesyMail";

type Payload = {
  draft_gemini?: string;
  draft_cursor?: string;
  draft_ja?: string;
  yoritoori_appended?: boolean;
  sent_at?: string;
  sent_to?: string;
  gmail_sent_from?: string;
  gmail_sent_account?: string;
  gmail_sent_id?: string;
  cursor_revise?: CursorReviseState;
  re_vendor_reply?: boolean;
  vendor_id?: string;
  vendor_name?: string;
  has_property_signal?: boolean;
  last_send_error?: string;
};

type Props = {
  id: string;
  path: string;
  subject: string | null;
  toEmail: string | null;
  partner?: string | null;
  folder?: string | null;
  /** partner のとき OneDrive やり取りの位置づけを表示 */
  lane?: string | null;
  draftText: string | null;
  originalBody?: string | null;
  /** 英語下書きの読取用和訳（編集・送信は draftText） */
  draftJa?: string | null;
  payload: Payload | null | unknown;
  status: string;
  gmailReady: boolean;
  resolvedTo?: string;
  toSource?: string;
};

type Tab = "edit" | "gemini" | "cursor";

function readCursorRevise(payload: Payload | null | unknown): CursorReviseState | null {
  const pl = (payload && typeof payload === "object" ? payload : {}) as Payload;
  const cr = pl.cursor_revise;
  if (!cr || typeof cr !== "object") return null;
  return cr;
}

function formatJst(iso: string | null | undefined): string {
  if (!iso) return "";
  try {
    return new Date(iso).toLocaleString("ja-JP", {
      timeZone: "Asia/Tokyo",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return String(iso);
  }
}

function gmailSentUrl(account: string | null | undefined): string {
  const a = (account || "").toLowerCase();
  if (a === "admin") {
    return "https://mail.google.com/mail/u/?authuser=admin%40livingsupport-matsu.co.jp#sent";
  }
  if (a === "m19m") {
    return "https://mail.google.com/mail/u/?authuser=m19m.hrts83%40gmail.com#sent";
  }
  return "https://mail.google.com/mail/u/?authuser=matsuno.estate%40gmail.com#sent";
}

export default function DraftWorkbench({
  id,
  path,
  subject,
  toEmail,
  partner,
  folder,
  lane,
  draftText,
  originalBody,
  draftJa,
  payload,
  status,
  gmailReady,
  resolvedTo,
  toSource,
}: Props) {
  const router = useRouter();
  const toast = useToast();
  const pl = (payload && typeof payload === "object" ? payload : {}) as Payload;
  const gemini = (pl.draft_gemini || "").trim();
  const cursor = (pl.draft_cursor || "").trim();
  const jaDraft = (draftJa || pl.draft_ja || "").trim();

  const initialTo = (resolvedTo || toEmail || "").trim();
  const [tab, setTab] = useState<Tab>("edit");
  const [draft, setDraft] = useState(draftText || "");
  const [to, setTo] = useState(initialTo);
  const [instruction, setInstruction] = useState("");
  const [engine, setEngine] = useState<ReviseEngine>("gemini");
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(() =>
    typeof pl.last_send_error === "string" && pl.last_send_error.trim()
      ? pl.last_send_error.trim()
      : null,
  );
  const [justSent, setJustSent] = useState(false);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [pending, start] = useTransition();
  const [tavilyQ, setTavilyQ] = useState(() =>
    [subject, partner].filter(Boolean).join(" ").trim().slice(0, 120),
  );
  const [polling, setPolling] = useState(() => {
    const cr = readCursorRevise(payload);
    return cr?.status === "queued" || cr?.status === "running";
  });

  const [candidate, setCandidate] = useState("");
  const [cloudAvailable, setCloudAvailable] = useState(false);
  const [localStatus, setLocalStatus] = useState("");
  const started = useRef(false);
  const active = useRef(true);
  const applied = useRef("");
  useEffect(() => {
    active.current = true;
    if (lane !== "partner" || status !== "pending") return;
    let cancelled = false;
    const refresh = async (op: "start" | "status") => {
      const r = await partnerDraftJob(id, op);
      if (cancelled || !active.current) return;
      if (!r.ok) { if (op === "start") setErr(r.error); return; }
      setCloudAvailable(r.cloudAvailable);
      setLocalStatus(r.status);
      if (r.candidate) { setCandidate(r.candidate); if (applied.current !== r.jobId) { applied.current = r.jobId; setDraft(d => preservePartnerDraft(d, r.candidate)); } }
    };
    if (!started.current && shouldStartPartnerDraft(lane, status, originalBody || "", draftText || "")) {
      started.current = true;
      void refresh("start");
    } else void refresh("status");
    const timer = setInterval(() => void refresh("status"), 2500);
    return () => { cancelled = true; active.current = false; clearInterval(timer); };
  }, [id, lane, status, originalBody, draftText]);

  const courtesy = lane === "partner" && status === "pending" && !draft.trim() && isCourtesyOnly(originalBody);
  const previewSubject = useMemo(() => {
    const s = (subject || "").trim() || "（件名なし）";
    return /^re:/i.test(s) ? s : `Re: ${s}`;
  }, [subject]);

  const sentAccount = String(
    pl.gmail_sent_account || (lane === "general" ? "admin" : "estate"),
  );
  const sentTo = String(pl.sent_to || toEmail || resolvedTo || "");
  const sentFrom = String(pl.gmail_sent_from || "");
  const sentAtLabel = formatJst(pl.sent_at);
  const showSentReceipt = status === "sent" || justSent;

  useEffect(() => {
    if (typeof window === "undefined") return;
    const q = new URLSearchParams(window.location.search);
    if (q.get("justSent") !== "1") return;
    setJustSent(true);
    toast.push("送りました（Gmail 送信完了）", {
      tone: "ok",
      durationMs: 8000,
    });
    q.delete("justSent");
    const next = `${window.location.pathname}${q.toString() ? `?${q}` : ""}`;
    window.history.replaceState({}, "", next);
    // 初回クエリ消化のみ
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!polling) return;
    let cancelled = false;
    let ticks = 0;
    const tick = async () => {
      ticks += 1;
      const r = await getCursorReviseStatus(id);
      if (cancelled) return;
      if (!r.ok) {
        setErr(r.error);
        return;
      }
      const st = r.revise?.status;
      if (st === "done") {
        if (r.draft) setDraft(r.draft);
        setMsg("Jarvis Cloud／Mac で見直し完了");
        setErr(null);
        setPolling(false);
        setTab("cursor");
        router.refresh();
        return;
      }
      if (st === "error") {
        setErr(r.revise?.error || "Jarvis Cloud 見直しに失敗しました");
        setPolling(false);
        router.refresh();
        return;
      }
      if (ticks >= 80) {
        setErr(
          "見直しがタイムアウトしました。Mac が起動中か、launchd ワーカーを確認してください。",
        );
        setPolling(false);
        return;
      }
      if (st === "queued" || st === "running") {
        const via =
          r.revise?.via === "mac_fallback"
            ? "（Jarvis Cloud 不可のためローカル Mac へ移行）"
            : "";
        setMsg(
          st === "running"
            ? `見直し中…${via}`
            : `Mac キュー待ち…${via}`,
        );
      }
    };
    void tick();
    const t = setInterval(() => {
      void tick();
    }, 2500);
    return () => {
      cancelled = true;
      clearInterval(t);
    };
  }, [polling, id, router]);

  function applyTab(t: Tab) {
    setTab(t);
    if (t === "gemini" && gemini) setDraft(gemini);
    if (t === "cursor" && cursor) setDraft(cursor);
    if (t === "edit" && draftText) setDraft(draftText);
  }

  function localCursorCopy() {
    const block = [
      "【ローカル Cursor 用】パートナー返信の見直し",
      `id: ${id}`,
      `To: ${to || toEmail || "（未設定）"}`,
      `Subject: ${previewSubject}`,
      partner ? `partner: ${partner}` : "",
      folder ? `folder: ${folder}` : "",
      instruction.trim() ? `見直し指示: ${instruction.trim()}` : "",
      "----- 下書き -----",
      draft,
      "-----",
      "確認後: yoritoori_send.py またはダッシュボードから送信",
    ]
      .filter(Boolean)
      .join("\n");
    void navigator.clipboard.writeText(block);
    setMsg("ローカル Cursor 用テキストをコピーしました");
    setErr(null);
  }

  return (
    <div className="draft-workbench">
      {lane === "partner" && <section aria-label="定額AIの下書き">
        <p>定額AI（CLIはMacで実行・推論にはネット接続が必要）</p>
        <p role="status">{localStatus === "done" ? "新しい案ができました" : localStatus === "error" ? "定額AIが失敗しました" : localStatus ? "定額AIで作成中です" : courtesy ? "お礼・了解だけのメールのようなので、下書きは自動で始めていません" : "返信対象の全文を確認します"}</p>
        {courtesy && !localStatus && <button type="button" className="btn" disabled={pending} onClick={() => start(async () => {
          setErr(null);
          const r = await partnerDraftJob(id, "start");
          if (!r.ok) setErr(r.error); else { active.current = true; setLocalStatus(r.status); }
        })}>下書きを作る</button>}
        {candidate && <details open><summary>新しい案（編集中の文面は保持）</summary><pre className="orig-body">{candidate}</pre><button type="button" className="btn" onClick={() => { setDraft(candidate); setTab("edit"); }}>この案を編集欄に入れる</button></details>}
        {cloudAvailable && <button type="button" className="btn" disabled={pending} onClick={() => start(async () => {
          active.current = false;
          const r = await partnerDraftJob(id, "cloud");
          if (!r.ok) { setErr(r.error); active.current = true; return; }
          setCandidate(r.candidate); setLocalStatus("done");
        })}>Cloudで作る（毎回選択・課金許可が必要）</button>}
      </section>}
      <aside className="draft-positioning" aria-label="下書きの位置づけ">
        {lane === "partner" ? (
          <>
            <p className="draft-positioning-title">パートナー返信の位置づけ</p>
            <ul>
              <li>
                <strong>初稿</strong>
                … OneDrive の <code>5.やり取り.md</code>{" "}
                全文と最近の履歴、採用済みの言い回しからMacで作成
              </li>
              <li>
                <strong>見直し</strong>
                … 元メール全文と最近の履歴、いまの下書きと指示から新しい案を作成
              </li>
              <li>
                <strong>経緯を足すとき</strong>
                … 指示に要点を書くか、下書きを手で追記
              </li>
            </ul>
          </>
        ) : pl.re_vendor_reply ? (
          <>
            <p className="draft-positioning-title">地場業者返信（Bot2 milestone）</p>
            <ul>
              <li>
                <strong>初稿</strong>
                … <code>kurashift_re_vendor_reply_template.yaml</code>{" "}
                から自動生成（ブロック対象ではありません）
              </li>
              <li>
                <strong>送信</strong>
                … estate から返信。確認モーダル後に Gmail 送信
              </li>
              <li>
                <strong>物件PDF</strong>
                … 併走で <code>property_mail_match</code> → KURASHIFT deals
              </li>
              {pl.vendor_id ? (
                <li>
                  <strong>リスト</strong> … {pl.vendor_id}
                  {pl.vendor_name ? `（${pl.vendor_name}）` : ""}
                </li>
              ) : null}
            </ul>
          </>
        ) : (
          <>
            <p className="draft-positioning-title">返信下書きの位置づけ</p>
            <ul>
              <li>
                <strong>初稿</strong>
                … 受信メール／スレッド文脈から作成
              </li>
              <li>
                <strong>見直し</strong>
                … いまの下書き＋下の指示のみ（元メールは再読しません）
              </li>
            </ul>
          </>
        )}
      </aside>

      <div className="draft-tabs">
        <button
          type="button"
          className={tab === "edit" ? "draft-tab on" : "draft-tab"}
          onClick={() => applyTab("edit")}
        >
          編集中
        </button>
        {gemini ? (
          <button
            type="button"
            className={tab === "gemini" ? "draft-tab on" : "draft-tab"}
            onClick={() => applyTab("gemini")}
          >
            定額AI案
          </button>
        ) : null}
        {cursor ? (
          <button
            type="button"
            className={tab === "cursor" ? "draft-tab on" : "draft-tab"}
            onClick={() => applyTab("cursor")}
          >
            Cursor案
          </button>
        ) : null}
      </div>

      {jaDraft ? (
        <>
          <p className="mail-body-label">下書きの和訳（送信用ではない）</p>
          <pre className="orig-body">{jaDraft}</pre>
        </>
      ) : null}
      <textarea
        className="draft-textarea"
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        rows={12}
        placeholder="返信下書き"
      />

      <label className="draft-instruction-label">
        宛先 To
        <input
          className="draft-instruction"
          value={to}
          onChange={(e) => setTo(e.target.value)}
          placeholder="例: suzuki@homeplanner.co.jp"
        />
      </label>
      {!initialTo ? (
        <p className="draft-err">
          宛先が未設定でした。連絡先から補完できない場合は手入力するか、チャットで送付先を指定してください。
        </p>
      ) : toSource === "contacts" ? (
        <p className="draft-hint">宛先は連絡先一覧から補完（{partner || folder || "—"}）</p>
      ) : null}

      <label className="draft-instruction-label">
        見直し指示（任意）
        <input
          className="draft-instruction"
          value={instruction}
          onChange={(e) => setInstruction(e.target.value)}
          placeholder={
            lane === "partner"
              ? "例: もう少し短く／署名依頼の件も一文入れて"
              : "例: もう少し短く、丁寧に"
          }
        />
      </label>
      <div className="tavily-row">
        <label className="draft-instruction-label" style={{ flex: 1 }}>
          Web下調べ（Tavily・送信しない）
          <input
            className="draft-instruction"
            value={tavilyQ}
            onChange={(e) => setTavilyQ(e.target.value)}
            placeholder="検索語（件名・トピック）"
            disabled={pending || polling}
          />
        </label>
        <div className="tavily-actions">
          <button
            type="button"
            className="btn"
            disabled={pending || polling || !tavilyQ.trim()}
            onClick={() =>
              start(async () => {
                setErr(null);
                const r = await researchWithTavily(tavilyQ);
                if (!r.ok) {
                  setErr(r.error);
                  return;
                }
                setInstruction((prev) =>
                  prev.trim()
                    ? `${prev.trim()}\n\n${r.block}`
                    : `下調べを踏まえて丁寧に整えて。\n\n${r.block}`,
                );
                setMsg("Tavily の結果を見直し指示に追記しました（未送信）");
              })
            }
          >
            指示へ
          </button>
          <button
            type="button"
            className="btn"
            disabled={pending || polling || !tavilyQ.trim()}
            onClick={() =>
              start(async () => {
                setErr(null);
                const r = await researchWithTavily(tavilyQ);
                if (!r.ok) {
                  setErr(r.error);
                  return;
                }
                const quote = `\n\n---\n${r.block}\n---\n`;
                setDraft((prev) => `${prev.trimEnd()}${quote}`);
                setTab("edit");
                setMsg("Tavily の結果を下書き末尾に引用しました（未送信）");
              })
            }
          >
            下書き末尾へ
          </button>
        </div>
      </div>
      <p className="draft-hint">
        {lane === "partner" ? "定額AIは元メール全文・最近の履歴・採用済みの言い回しと指示を参照します。" : "見直しは下書きと指示を参照します。"}（{lane === "partner"
          ? "CLIはMacで実行、推論にはネット接続が必要"
          : "元メール全文は再読しない"}
        ）。Tavily は文脈注入のみで、送信確認ゲートは変わりません。
      </p>

      <fieldset className="draft-engine" hidden={lane === "partner"}>
        <legend>見直しエンジン</legend>
        <label className="draft-engine-opt">
          <input
            type="radio"
            name={`revise-engine-${id}`}
            checked={engine === "cursor"}
            onChange={() => setEngine("cursor")}
            disabled={pending || polling}
          />
          Jarvis Cloud
        </label>
        <label className="draft-engine-opt">
          <input
            type="radio"
            name={`revise-engine-${id}`}
            checked={engine === "gemini"}
            onChange={() => setEngine("gemini")}
            disabled={pending || polling}
          />
          定額AI（Mac）
        </label>
      </fieldset>
      {engine === "cursor" ? (
        <p className="draft-hint">
          Jarvis Cloud（Cursor Cloud Agent）が本線です。失敗・未キー・タイムアウト時は
          Mac ワーカーへ自動フォールバックし、その旨を表示します。
        </p>
      ) : null}

      <div className="draft-toolbar">
        <button
          type="button"
          className="btn"
          disabled={pending || polling}
          onClick={() =>
            start(async () => {
              setErr(null);
              const r = await saveTriageDraft(id, draft, path);
              if (!r.ok) setErr(r.error);
              else {
                setMsg("下書きを保存しました");
                router.refresh();
              }
            })
          }
        >
          下書き保存
        </button>
        <button
          type="button"
          className="btn primary"
          disabled={pending || polling || !draft.trim()}
          onClick={() =>
            start(async () => {
              setErr(null);
              if (lane === "partner") {
                const r = await partnerDraftJob(id, "start", instruction || "丁寧に整えて", draft);
                if (!r.ok) setErr(r.error); else { active.current = true; setLocalStatus(r.status); setMsg("定額AIに見直しを依頼しました"); }
                return;
              }
              const r = await reviseTriageDraft(
                id,
                instruction,
                draft,
                path,
                engine,
              );
              if (!r.ok) {
                setErr(r.error);
                return;
              }
              if (engine === "cursor" && r.queued) {
                setMsg(r.message || "Jarvis Cloud／Mac にキューしました");
                setPolling(true);
                router.refresh();
                return;
              }
              if (r.draft) setDraft(r.draft);
              setMsg(r.message || "見直し完了");
              router.refresh();
            })
          }
        >
          {polling
            ? "見直し中…"
            : engine === "cursor"
              ? "Jarvis Cloudで見直し"
              : "定額AIで見直し"}
        </button>
        <button type="button" className="btn" onClick={localCursorCopy}>
          ローカルCursor用コピー
        </button>
        {status === "pending" ? (
          <button
            type="button"
            id="draft-send-open"
            className="btn primary"
            disabled={pending || polling || !draft.trim() || !to.trim()}
            onClick={() => {
              setConfirmOpen(true);
              setErr(null);
            }}
          >
            送信…
          </button>
        ) : null}
      </div>

      {!gmailReady && status === "pending" ? (
        <p className="draft-hint">
          サーバー送信シークレット未設定のため、送信ボタンは失敗する場合があります。そのときはローカル
          Cursor / yoritoori_send を使ってください。
        </p>
      ) : null}

      {showSentReceipt ? (
        <div className="send-receipt" role="status" aria-live="polite">
          <p className="send-receipt-title">送りました</p>
          {sentAtLabel ? <p>送信時刻: {sentAtLabel}</p> : null}
          {sentTo ? <p>宛先: {sentTo}</p> : null}
          {sentFrom ? <p>差出: {sentFrom}</p> : null}
          <p>
            件名: {previewSubject}
          </p>
          <p className="send-receipt-hint">
            ダッシュボードの確認:{" "}
            <a href={lane === "partner" ? "/partner/sent" : "/general/sent"}>
              {lane === "partner" ? "パートナー" : "その他メール"}の送信済み
            </a>
            {" · "}
            <a href={gmailSentUrl(sentAccount)} target="_blank" rel="noreferrer">
              Gmail 送信トレイ
            </a>
            でも確認できます。
          </p>
        </div>
      ) : null}

      {msg ? <p className="draft-ok">{msg}</p> : null}
      {err ? <p className="draft-err">{err}</p> : null}

      {confirmOpen ? (
        <div className="send-confirm-backdrop" role="dialog" aria-modal>
          <div className="send-confirm">
            <h3>送信確認</h3>
            <p className="meta">まだ送っていません。内容を確認してください。</p>
            <p>
              <strong>To:</strong> {to || "（未設定）"}
            </p>
            <p>
              <strong>Subject:</strong> {previewSubject}
            </p>
            <pre className="draft-body">{draft}</pre>
            <div className="draft-toolbar">
              <button
                type="button"
                className="btn"
                onClick={() => setConfirmOpen(false)}
              >
                戻る
              </button>
              <button
                type="button"
                className="btn primary"
                disabled={pending || !to.trim()}
                onClick={() =>
                  start(async () => {
                    setErr(null);
                    // 手入力 To を先に下書き保存メタへ（from_email 更新は send 側でも実施）
                    await saveTriageDraft(id, draft, path);
                    const r = await sendTriageAfterConfirm(
                      id,
                      draft,
                      path,
                      true,
                      to.trim(),
                    );
                    if (!r.ok) {
                      setErr(r.error);
                      toast.push(r.error || "送信に失敗しました", "err");
                      return;
                    }
                    setConfirmOpen(false);
                    setJustSent(true);
                    setMsg("送りました");
                    toast.push("送りました（Gmail 送信完了）", {
                      tone: "ok",
                      durationMs: 8000,
                    });
                    const sep = path.includes("?") ? "&" : "?";
                    router.push(`${path}${sep}justSent=1`);
                    router.refresh();
                  })
                }
              >
                これで送っていいです
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
