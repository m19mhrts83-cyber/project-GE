"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useSpeech } from "./useSpeech";
import type { DeskCard } from "@/lib/deskCore";
import { defaultSender, mailboxLabel, senderOptions, type SenderCheck } from "@/lib/replySender";

/**
 * 判断デスクの返信欄（2026-11-17）。Jarvis の画面へ飛ばずに、ここで
 *   過去に送った返信を見る → 声（または文字）で指示 → 下書き → 誤字脱字・指示で直す → 送信
 * まで済ませる。下書き作成・送信の中身は Jarvis 側（Slack の返信モーダルと同じ処理）。
 * AI は Mac の定額枠が既定。Mac がスリープ等で応答しないときだけ「従量課金の Gemini で作りますか？」と
 * 聞き、押されたその1回だけ Gemini を使う（自動では切り替えない）。送信は「送信する」→「この宛先で送る」の二段。
 * 送信元（差出人）は画面で選ぶ。既定は estate（届いた受信箱が admin でも。松野さん 12/12）。
 * Jarvis が「その名義では送れない」と返した名義は選べない。「Gmail に下書き保存」は送らずに下書きだけ作る。
 */

type Past = { id: string; subject: string; at: string; to: string; body: string };
type Log = { folder?: string; notice: string; tail: string } | null;

function uid(): string {
  try {
    return crypto.randomUUID();
  } catch {
    return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
  }
}

function addrOf(raw: string): string {
  const m = String(raw || "").match(/<([^>]+)>/);
  const a = (m ? m[1] : raw).trim().toLowerCase();
  return /^[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+$/.test(a) ? a : "";
}

function ymd(iso: string): string {
  const t = Date.parse(iso || "");
  if (!Number.isFinite(t)) return "";
  const d = new Date(t + 9 * 3600_000);
  return `${d.getUTCFullYear()}/${d.getUTCMonth() + 1}/${d.getUTCDate()}`;
}

type Res = {
  ok?: boolean;
  pending?: boolean;
  text?: string;
  changes?: string[];
  message?: string;
  engine?: string;
  macAlive?: boolean;
  macAgeSec?: number | null;
  gemini?: boolean;
  senders?: SenderCheck[];
};
type Op = "compose" | "proofread" | "revise";
const OP_LABEL: Record<Op, string> = { compose: "下書き作成", proofread: "誤字脱字チェック", revise: "見直し" };

async function call(body: unknown): Promise<Res> {
  try {
    const r = await fetch("/api/desk/reply", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    });
    return (await r.json()) as Res;
  } catch (e) {
    return { ok: false, message: e instanceof Error ? e.message : "つながりませんでした" };
  }
}

export default function ReplyComposer({
  card,
  dash,
  onSent,
  onBack,
}: {
  card: DeskCard;
  dash: string;
  onSent: (message: string) => void;
  onBack: () => void;
}) {
  const [past, setPast] = useState<Past[] | null>(null);
  const [log, setLog] = useState<Log>(null);
  const [instr, setInstr] = useState("");
  const [viaVoice, setViaVoice] = useState(false);
  const [draft, setDraft] = useState(card.draftText);
  const [to, setTo] = useState(addrOf(card.fromEmail));
  /** 送信元。既定は estate（受信箱に関係なく）。Jarvis の確認で estate が使えないと分かったときだけ別の名義へ */
  const [account, setAccount] = useState<string>("estate");
  const [senderChecks, setSenderChecks] = useState<SenderCheck[] | null>(null);
  const senderTouched = useRef(false);
  /** 同じ本文・宛先・送信元で Gmail 下書きを何度も作らない（直したら、また保存できる） */
  const [savedKey, setSavedKey] = useState("");
  /** Chatwork の返信待ち: 送れるのは名簿に登録されたルームだけ。推定が無ければ選ぶまで送れない */
  const [cwRooms, setCwRooms] = useState<{ id: string; name: string }[]>([]);
  const [room, setRoom] = useState("");
  const [busy, setBusy] = useState<"" | "compose" | "proofread" | "revise" | "send" | "gmail_draft">("");
  const [note, setNote] = useState("");
  const [changes, setChanges] = useState<string[]>([]);
  const [confirm, setConfirm] = useState(false);
  /** Mac が応答しないとき「従量課金の Gemini で作るか」を聞く */
  const [askPaid, setAskPaid] = useState<{ op: Op; why: string } | null>(null);
  const openedAt = useRef(Date.now());
  const assist = useRef({ proofread: 0, revise: 0 });

  const speech = useSpeech((text) => {
    setViaVoice(true);
    setInstr((s) => (s ? `${s}${/[。、！？\s]$/.test(s) ? "" : "。"}${text}` : text));
  });

  useEffect(() => {
    let alive = true;
    fetch(`/api/desk/reply?item=${encodeURIComponent(card.id)}`, { cache: "no-store" })
      .then((r) => r.json())
      .then((j) => {
        if (!alive) return;
        setPast(Array.isArray(j?.past) ? j.past : []);
        setLog(j?.log && typeof j.log.tail === "string" ? j.log : null);
        if (j?.chatwork && Array.isArray(j.chatwork.rooms)) {
          setCwRooms(j.chatwork.rooms);
          setRoom(String(j.chatwork.guess || ""));
        }
      })
      .catch(() => alive && setPast([]));
    return () => {
      alive = false;
    };
  }, [card.id]);

  // 送信元ごとに送れるか（AI は使わない。Gmail の名義確認だけ）。失敗しても選べるまま「未確認」と出す
  useEffect(() => {
    if (card.isChatwork) return;
    let alive = true;
    call({ itemId: card.id, op: "senders" }).then((r) => {
      if (!alive) return;
      const list = r.ok && Array.isArray(r.senders) ? r.senders : null;
      setSenderChecks(list ?? []);
      if (list && !senderTouched.current) setAccount(defaultSender(list));
    });
    return () => {
      alive = false;
    };
  }, [card.id, card.isChatwork]);

  /**
   * 下書き系。既定は Mac の定額 AI。Mac の係が止まっている（スリープ等）ときや、1分待っても返らないときは
   * 「従量課金の Gemini で作りますか？」と聞く。Gemini は押されたその1回だけ（engine=gemini）。
   */
  const run = useCallback(
    async (op: Op, engine: "flat" | "gemini" = "flat", skipCheck = false) => {
      if (busy) return;
      if (speech.listening) speech.stop();
      if (op === "revise" && !instr.trim()) {
        setNote("直し方をひとこと話すか書いてください（例: もう少し短く、日程は来週で）");
        return;
      }
      setAskPaid(null);
      setChanges([]);
      const key = `lw-reply-${op}-${uid()}`;
      const body = {
        itemId: card.id,
        op,
        draft,
        instruction: op === "proofread" ? "" : instr,
        subject: card.subject,
        input: viaVoice ? "voice" : "text",
        idemKey: key,
        engine,
      };
      setBusy(op);
      if (engine === "flat" && !skipCheck) {
        // Mac の係が止まっていれば、待たずに聞く（AI は使わない確認）
        setNote("Mac の定額AIの様子を見ています…");
        const st = await call({ itemId: card.id, op: "status" });
        if (st.ok && st.macAlive === false && st.gemini) {
          setBusy("");
          setNote("");
          const ago = typeof st.macAgeSec === "number" ? `${Math.round(st.macAgeSec / 60)}分` : "しばらく";
          setAskPaid({ op, why: `Mac の定額AIが${ago}応答していません（スリープ中かもしれません）` });
          return;
        }
      }
      setNote(
        engine === "gemini"
          ? `従量課金の Gemini で${OP_LABEL[op]}しています…`
          : op === "compose"
            ? "下書きを作っています（Mac の定額AI・1分ほど）…"
            : op === "proofread"
              ? "誤字脱字を見ています…"
              : "指示どおり直しています…",
      );
      const r = await call(body);
      setBusy("");
      if (r.pending) {
        setNote("");
        setAskPaid({ op, why: "Mac の定額AIが1分たっても返してきません（混んでいるか、止まっています）" });
        return;
      }
      if (r.ok && r.text) {
        const paid = r.engine === "gemini" ? "（Gemini・従量課金）" : "";
        setDraft(r.text);
        setChanges(r.changes || []);
        if (op !== "compose") assist.current[op] += 1;
        if (op !== "proofread") {
          setInstr("");
          setViaVoice(false);
        }
        setNote(
          op === "compose"
            ? `✍️ ${r.message || "下書きを作りました"}${paid}。読んで直してから送信してください`
            : op === "proofread"
              ? r.changes?.length
                ? `✅ 誤字脱字を直しました${paid}（下に直した所）`
                : `✅ 誤字脱字は見つかりませんでした${paid}`
              : `✅ 指示どおり直しました${paid}`,
        );
      } else {
        setNote(`❌ ${r.message || "作れませんでした"}（本文はそのままです）`);
      }
    },
    [busy, speech, instr, card.id, card.subject, draft, viaVoice],
  );

  const send = useCallback(async () => {
    if (busy) return;
    if (speech.listening) speech.stop();
    setBusy("send");
    setNote("送信しています…");
    const r = await call({
      itemId: card.id,
      op: "send",
      draft,
      ...(card.isChatwork ? { room } : { to, account }),
      openedAt: openedAt.current,
      assist: assist.current,
    });
    setBusy("");
    setConfirm(false);
    if (r.ok) onSent(r.message || "送信しました");
    else setNote(`❌ ${r.message || "送れませんでした"}（本文はそのままです）`);
  }, [busy, speech, card.id, card.isChatwork, draft, to, account, room, onSent]);

  /** Gmail の下書きに保存するだけ（送らない）。選んだ送信元の受信箱に入る */
  const saveGmailDraft = useCallback(async () => {
    if (busy) return;
    if (speech.listening) speech.stop();
    setBusy("gmail_draft");
    setNote("Gmail に下書きを保存しています…");
    const r = (await call({ itemId: card.id, op: "gmail_draft", draft, to, account })) as Res & { from?: string };
    setBusy("");
    if (r.ok) setSavedKey(`${account}\n${to}\n${draft}`);
    setNote(r.ok ? `📝 ${r.message || "下書きを保存しました"}` : `❌ ${r.message || "下書きを保存できませんでした"}（本文はそのままです）`);
  }, [busy, speech, card.id, draft, to, account]);
  const draftSaved = savedKey === `${account}\n${to}\n${draft}`;

  const hasDraft = Boolean(draft.trim());
  const senders = senderOptions(senderChecks);
  const sender = senders.find((x) => x.k === account);
  const senderOk = Boolean(sender?.usable);
  const inbox = mailboxLabel(card.account);
  const roomName = cwRooms.find((r) => r.id === room)?.name || "";
  const canSend = hasDraft && (card.isChatwork ? Boolean(roomName) : senderOk);

  return (
    <section className="reply" aria-label="返信">
      <div className="reply-head">
        <span className="eyebrow acc">返信</span>
        <a className="meta" href={`${dash}/mail/${encodeURIComponent(card.id)}`} target="_blank" rel="noopener noreferrer">
          添付・HTML は Jarvis で
        </a>
      </div>

      <details className="reply-past" open={Boolean(past && past.length)}>
        <summary>
          この相手に送った過去の返信{past ? `（${past.length}通）` : "（読み込み中）"}
        </summary>
        {past && !past.length ? <p className="meta">このアプリから送った記録はまだありません。下の「前のやりとり」も見てください。</p> : null}
        {(past || []).map((p, i) => (
          <details key={p.id} className="reply-past-one" open={i === 0}>
            <summary>
              <span className="mono">{ymd(p.at)}</span> {p.subject}
            </summary>
            <pre className="reply-pre">{p.body}</pre>
          </details>
        ))}
      </details>

      {log ? (
        <details className="reply-past">
          <summary>{log.folder?.startsWith("台帳") ? "最近のやり取り（台帳・チャネル横断）" : "やり取りログ（md）の末尾"}</summary>
          <p className="meta">{log.notice}。下書きを作るときはこれも読ませます。</p>
          <pre className="reply-pre">{log.tail}</pre>
        </details>
      ) : null}

      <div className="reply-instr">
        <div className="reply-row">
          <label htmlFor="reply-instr" className="eyebrow">
            どう返すか（声でも文字でも）
          </label>
          {speech.supported ? (
            <button
              type="button"
              className={`mic${speech.listening ? " on" : ""}`}
              onClick={() => (speech.listening ? speech.stop() : speech.start())}
              aria-pressed={speech.listening}
            >
              <span className="wave" aria-hidden="true">
                <i />
                <i />
                <i />
              </span>
              {speech.listening ? "止める" : "話す"}
            </button>
          ) : null}
        </div>
        <textarea
          id="reply-instr"
          rows={3}
          value={instr + (speech.listening && speech.interim ? speech.interim : "")}
          onChange={(e) => {
            setInstr(e.target.value);
          }}
          readOnly={speech.listening}
          placeholder="例: 了解です、来週火曜の午後で調整したいと返して。前回お願いした見積もりのお礼も一言"
        />
        {speech.error ? <p className="meta" style={{ color: "var(--alert)" }}>{speech.error}</p> : null}
        <div className="btn-row">
          <button className="primary" onClick={() => void run("compose")} disabled={Boolean(busy)}>
            {busy === "compose" ? "作成中…" : hasDraft ? "この指示で作り直す" : "この指示で下書きを作る"}
          </button>
          {hasDraft ? (
            <button onClick={() => void run("revise")} disabled={Boolean(busy) || !instr.trim()}>
              {busy === "revise" ? "直し中…" : "この指示で今の下書きを直す"}
            </button>
          ) : null}
        </div>
      </div>

      <div className="reply-draft">
        <div className="reply-row">
          <label htmlFor="reply-draft" className="eyebrow">
            下書き（そのまま直せます）
          </label>
          <button className="ghost" onClick={() => void run("proofread")} disabled={Boolean(busy) || !hasDraft}>
            {busy === "proofread" ? "点検中…" : "誤字脱字チェック"}
          </button>
        </div>
        <textarea id="reply-draft" rows={12} value={draft} onChange={(e) => setDraft(e.target.value)} placeholder="下書きはまだありません。上で指示して作るか、ここに直接書いてください" />
        {changes.length ? (
          <ul className="reply-changes">
            {changes.map((c, i) => (
              <li key={i}>{c}</li>
            ))}
          </ul>
        ) : null}
      </div>

      {card.isChatwork ? (
        <div className="reply-to">
          <label>
            送り先（Chatwork）
            <select value={room} onChange={(e) => setRoom(e.target.value)}>
              <option value="">選んでください</option>
              {cwRooms.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.name}
                </option>
              ))}
            </select>
          </label>
          {cwRooms.length === 0 ? <p className="meta">名簿にこの相手の Chatwork ルームが無いため、ここからは送れません。</p> : null}
        </div>
      ) : (
        <div className="reply-to">
          <fieldset className="reply-sender">
            <legend className="eyebrow">送信元（差出人）</legend>
            {senders.map((o) => (
              <label key={o.k} className={`reply-sender-one${o.usable ? "" : " off"}`}>
                <input
                  type="radio"
                  name="reply-sender"
                  value={o.k}
                  checked={account === o.k}
                  disabled={!o.usable || Boolean(busy)}
                  onChange={() => {
                    senderTouched.current = true;
                    setAccount(o.k);
                  }}
                />
                <span>
                  {o.label}
                  {o.k === "estate" ? "（既定）" : ""} {o.addr ? <span className="meta">{o.addr}</span> : null}
                  {o.note ? <span className="meta">・{o.usable ? o.note : `送れません: ${o.note}`}</span> : null}
                </span>
              </label>
            ))}
            {inbox ? <p className="meta">このメールの宛先（届いた名義）: {inbox}</p> : null}
            {account !== "estate" && senders.find((x) => x.k === "estate")?.usable ? (
              <p className="meta">基本は estate です。{account} から送るのは、この1通だけの選択です。</p>
            ) : null}
            {!senderOk ? <p className="meta" style={{ color: "var(--alert)" }}>この送信元では送れません。別の送信元を選んでください。</p> : null}
          </fieldset>
          <details>
            <summary>宛先 {to || "（Jarvis が推定）"}</summary>
            <label>
              宛先
              <input type="email" value={to} onChange={(e) => setTo(e.target.value.trim())} placeholder="空なら本文から推定します" />
            </label>
          </details>
        </div>
      )}

      {note ? <p className="meta reply-note" role="status">{note}</p> : null}

      {askPaid ? (
        <div className="reply-confirm" role="alertdialog" aria-label="従量課金の確認">
          <p>
            {askPaid.why}。<b>従量課金の Gemini</b> で{OP_LABEL[askPaid.op]}しますか？
            <span className="meta">（この1回だけ。1回あたり1円前後の見込み）</span>
          </p>
          <div className="btn-row">
            <button className="primary" onClick={() => void run(askPaid.op, "gemini")} disabled={Boolean(busy)}>
              Gemini で{OP_LABEL[askPaid.op]}（従量課金）
            </button>
            <button onClick={() => void run(askPaid.op, "flat", true)} disabled={Boolean(busy)}>
              Mac をもう少し待つ
            </button>
            <button className="ghost" onClick={() => setAskPaid(null)}>
              やめる
            </button>
          </div>
        </div>
      ) : null}

      {confirm ? (
        <div className="reply-confirm">
          <p>
            {card.isChatwork ? (
              <>
                Chatwork の <b>「{roomName}」</b> へ送ります。よろしいですか？
              </>
            ) : (
              <>
                <b>{to || "（推定した宛先）"}</b> へ <b>{sender?.addr || account}</b>（{account}）から送ります。よろしいですか？
              </>
            )}
          </p>
          <div className="btn-row">
            <button className="primary" onClick={() => void send()} disabled={Boolean(busy)}>
              {busy === "send" ? "送信中…" : card.isChatwork ? "このルームに送る" : "この宛先で送る"}
            </button>
            <button onClick={() => setConfirm(false)} disabled={busy === "send"}>
              やめる
            </button>
          </div>
        </div>
      ) : (
        <div className="btn-row">
          <button className="primary" onClick={() => setConfirm(true)} disabled={Boolean(busy) || !canSend}>
            送信する
          </button>
          {!card.isChatwork ? (
            <button onClick={() => void saveGmailDraft()} disabled={Boolean(busy) || !canSend || draftSaved}>
              {busy === "gmail_draft" ? "保存中…" : draftSaved ? "Gmail に保存済み" : "Gmail に下書き保存（送らない）"}
            </button>
          ) : null}
          <button onClick={onBack} disabled={busy === "send"}>
            判断に戻る
          </button>
        </div>
      )}
    </section>
  );
}
