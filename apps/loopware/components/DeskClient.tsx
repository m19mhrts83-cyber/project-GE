"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import Icon from "./Icon";
import LogJar, { type Bead } from "./LogJar";
import { logged } from "@/lib/logPulse";
import VoicePanel from "./VoicePanel";
import ReplyComposer from "./ReplyComposer";
import Skeleton from "./Skeleton";
import { useSwipe } from "./useSwipe";
import { UNDO_MS, swipeNeed, swipeTilt } from "@/lib/swipe";
import { invalidateDesk, takeDesk } from "./deskPrefetch";
import { isTypingTarget } from "@/lib/keys";
import { MAIL_REASON_TAGS, STAY_REASON_TAGS, type WeekTally } from "@/lib/decisionContract";
import { SENDER_POLICIES, type SenderPolicy } from "@/lib/senderPolicyCore";
import { agoLabel, stateLine, type DeskCard, type DeskChoice } from "@/lib/deskCore";

/**
 * 判断デスク（/desk?surface=triage）。メールを1件ずつ大きく出して判断する。
 * - 1 返信する＝採る（このデスクの返信欄で 声→下書き→直す→送信。2026-11-17〜）／2 見送る／3 迷う／4 ToDo／0 回答不要／5 回答済み
 *   （2026-12-05 松野さん: 1採る 2見送る 3迷う に全画面でそろえ、ToDo は 4 へ）
 * - 理由はすべて任意。押さなくても 5 秒で次へ
 * - 迷った・見ていないは NG に混ぜない（粒の色が違う）
 * - 表示から判断までの時間を測って一緒に残す
 * - 押した瞬間に次のカードを出す（保存は後ろで。断られたらカードを戻して知らせる・電波切れは端末に預かる。2026-12-05）
 */

type Phase =
  | { k: "card" }
  | { k: "reason"; key: string; choice: DeskChoice; itemId: string }
  | { k: "reply" };

const QUEUE_KEY = "loopware_desk_queue_v1";
const AUTO_MS = 5000;
/** /api/desk が一度に返す上限（lib/desk.ts の既定）。ここに届いたら全体の件数は分からない */
const DESK_PAGE = 30;

const MAIL_TAGS = (["no_reply", "self_or_grok", "handled", "notnow", "not_important", "other"] as const).map((k) => ({
  k,
  label: MAIL_REASON_TAGS[k],
}));
const STAY_TAGS = (Object.keys(STAY_REASON_TAGS) as (keyof typeof STAY_REASON_TAGS)[]).map((k) => ({
  k,
  label: STAY_REASON_TAGS[k],
}));

const CHOICE_BEAD: Record<DeskChoice, Bead> = { skip: "ng", todo: "take", done: "take", answered: "take", hesitate: "hesitate" };
const CHOICE_LABEL: Record<DeskChoice, string> = {
  skip: "見送りました",
  todo: "ToDo に入れました",
  done: "回答不要にしました",
  answered: "回答済みにしました",
  hesitate: "迷うにしました（NGにはしません）",
};

/** 右の列（PC幅だけ）に出す、直近に決めた判断 */
type RecentRow = { itemId: string; subject: string; outcome: string; note: string; at: string };
const RECENT_LABEL: Record<string, string> = { take: "採った", ng: "見送った", hesitate: "迷った", none: "未判断", later: "後で", note: "ひとこと" };

function uid(): string {
  try {
    return crypto.randomUUID();
  } catch {
    return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
  }
}

type Queued = { url: string; body: unknown };

function readQueue(): Queued[] {
  try {
    return JSON.parse(localStorage.getItem(QUEUE_KEY) || "[]") as Queued[];
  } catch {
    return [];
  }
}
function writeQueue(q: Queued[]) {
  try {
    localStorage.setItem(QUEUE_KEY, JSON.stringify(q.slice(-50)));
  } catch {
    /* 端末に置けなくても続ける */
  }
}

async function post(url: string, body: unknown): Promise<{ ok: boolean; status: number; json: Record<string, unknown> }> {
  // keepalive: 画面を閉じる直前に送る分（スワイプの保存待ち）も届くように
  const r = await fetch(url, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body), keepalive: true });
  let json: Record<string, unknown> = {};
  try {
    json = await r.json();
  } catch {
    /* 空 */
  }
  return { ok: r.ok && json.ok !== false, status: r.status, json };
}

export default function DeskClient() {
  const sp = useSearchParams();
  const item = sp.get("item");
  const fromKurashift = sp.get("from") === "kurashift";

  const [cards, setCards] = useState<DeskCard[] | null>(null);
  const [idx, setIdx] = useState(0);
  const [tallyWeek, setTallyWeek] = useState<WeekTally | null>(null);
  const [beads, setBeads] = useState<Bead[]>([]);
  const [recent, setRecent] = useState<RecentRow[]>([]);
  const [phase, setPhase] = useState<Phase>({ k: "card" });
  const [toast, setToast] = useState("");
  const [error, setError] = useState("");
  const [dash, setDash] = useState("https://jarvis-dashboard-amber.vercel.app");
  const [left, setLeft] = useState(AUTO_MS);
  const [selLine, setSelLine] = useState<number | null>(null);
  const [pending, setPending] = useState(0);
  const [showMore, setShowMore] = useState(false);
  const [capped, setCapped] = useState(false);
  const [undoLeft, setUndoLeft] = useState(0);
  const [autoClosed, setAutoClosed] = useState<{ id: string; subject: string; who: string; at: string }[]>([]);

  const idxRef = useRef(0);
  idxRef.current = idx;
  const shownAt = useRef<string>(new Date().toISOString());
  const firstTouch = useRef<string | null>(null);
  const card = cards ? cards[idx] : undefined;

  useEffect(() => {
    if (fromKurashift) document.documentElement.dataset.app = "kurashift";
  }, [fromKurashift]);

  // 端末に溜まった判断（電波が切れていた分）を送る。同じ鍵なので二重にはならない
  const flush = useCallback(async () => {
    const q = readQueue();
    if (!q.length) return setPending(0);
    const rest: Queued[] = [];
    for (const x of q) {
      try {
        const r = await post(x.url, x.body);
        if (!r.ok && r.status >= 500) rest.push(x);
      } catch {
        rest.push(x);
      }
    }
    writeQueue(rest);
    setPending(rest.length);
  }, []);

  useEffect(() => {
    void flush();
    (async () => {
      try {
        // item 指定なしなら、上部タブが先に読んでおいた分をそのまま使う
        const j = item
          ? await (await fetch(`/api/desk?surface=triage&item=${encodeURIComponent(item)}`, { cache: "no-store" })).json()
          : await takeDesk("desk");
        if (!j.ok) throw new Error(j.error || "読めませんでした");
        setCards(j.cards || []);
        setCapped(!item && Array.isArray(j.cards) && j.cards.length >= DESK_PAGE);
        setTallyWeek(j.tally || null);
        setRecent(Array.isArray(j.recent) ? (j.recent as RecentRow[]) : []);
        if (j.dashboard) setDash(j.dashboard);
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
        setCards([]);
      }
    })();
  }, [item, flush]);

  // 送り手の設定で自動で閉じた分（直近7日）。ここから戻せる
  useEffect(() => {
    fetch("/api/desk/auto-closed", { cache: "no-store" })
      .then((r) => r.json())
      .then((j) => setAutoClosed(Array.isArray(j?.items) ? j.items : []))
      .catch(() => undefined);
  }, []);

  const undoAuto = useCallback(async (id: string) => {
    try {
      const r = await post("/api/desk/auto-closed", { itemId: id, idemKey: `lw-undo-${uid()}` });
      if (r.ok) {
        setAutoClosed((a) => a.filter((x) => x.id !== id));
        flash("戻しました。この送り手は「毎回見る」にしました（次の読み込みから出ます）");
      } else {
        flash(String(r.json.error || "戻せませんでした"));
      }
    } catch {
      flash("戻せませんでした");
    }
  }, []);

  // カードが替わったら時計を戻す
  useEffect(() => {
    shownAt.current = new Date().toISOString();
    firstTouch.current = null;
    setSelLine(null);
    setShowMore(false);
  }, [idx, cards]);

  const touch = useCallback(() => {
    if (!firstTouch.current) firstTouch.current = new Date().toISOString();
  }, []);

  const next = useCallback(() => {
    setPhase({ k: "card" });
    setIdx((i) => i + 1);
  }, []);

  const pushRecent = useCallback((c: DeskCard, choice: DeskChoice) => {
    setRecent((r) =>
      [{ itemId: c.id, subject: c.subject, outcome: CHOICE_BEAD[choice], note: "", at: new Date().toISOString() }, ...r.filter((x) => x.itemId !== c.id)].slice(0, 5),
    );
  }, []);

  const flash = (s: string) => {
    setToast(s);
    window.setTimeout(() => setToast(""), 2400);
  };

  // 保存が断られたら、そのカードを今の位置に戻して知らせる（押した手応えの粒も取り消す）
  const revert = useCallback((c: DeskCard, why: string) => {
    setCards((cs) => {
      if (!cs) return cs;
      const at = Math.min(idxRef.current, cs.length);
      const rest = cs.filter((x, i) => !(i >= at && x.id === c.id));
      return [...rest.slice(0, at), c, ...rest.slice(at)];
    });
    setBeads((b) => b.slice(0, -1));
    setPhase({ k: "card" });
    flash(`保存できませんでした（${why}）。カードを戻しました`);
  }, []);

  // 保存を後ろで送る。断られたら戻す・電波切れ／5xx は端末に預かる
  const send = useCallback(
    async (c: DeskCard, choice: DeskChoice, body: Record<string, unknown>) => {
      try {
        const r = await post("/api/desk/decide", body);
        if (r.ok) {
          const n = (tallyWeek?.total || 0) + beads.length + 1;
          flash(`✓ ${CHOICE_LABEL[choice]}・判断ログに記録（今週 ${n} 件）`);
          logged({ beads: [CHOICE_BEAD[choice]], compact: true });
          return;
        }
        if (r.status >= 500) throw new Error(String(r.status));
        revert(c, String(r.json.error || "Jarvis 側で処理できませんでした"));
      } catch {
        writeQueue([...readQueue(), { url: "/api/desk/decide", body }]);
        setPending(readQueue().length);
        flash("電波が弱いので端末に預かりました。次に開いたとき送ります");
      }
    },
    [tallyWeek, beads.length, revert],
  );

  const bodyOf = useCallback(
    (c: DeskCard, choice: DeskChoice, key: string) => ({
      itemId: c.id,
      choice,
      idemKey: key,
      subject: c.subject,
      partner: c.who,
      lane: c.lane,
      appliedRules: c.appliedRules,
      timing: { shown_at: shownAt.current, first_touch_at: firstTouch.current, decided_at: new Date().toISOString() },
    }),
    [],
  );

  // スワイプは「元に戻す」を数秒出してから保存する（それまでは何も送らない）
  const [undo, setUndo] = useState<{ c: DeskCard; choice: DeskChoice } | null>(null);
  const swipeHold = useRef<{ c: DeskCard; choice: DeskChoice; body: Record<string, unknown>; timer: number } | null>(null);

  const commitSwipe = useCallback(() => {
    const h = swipeHold.current;
    if (!h) return;
    swipeHold.current = null;
    window.clearTimeout(h.timer);
    setUndo(null);
    void send(h.c, h.choice, h.body);
  }, [send]);

  const decide = useCallback(
    (choice: DeskChoice) => {
      if (!card) return;
      if (card.bodyClipped && choice !== "hesitate") return flash("原文未確認。全文を確認するまで判断できません。");
      commitSwipe();
      touch();
      const key = `lw-desk-${uid()}`;
      const body = bodyOf(card, choice, key);
      const c = card;
      invalidateDesk();
      // 先に次へ進める（楽観的更新）。粒も先に落とす
      setBeads((b) => [...b, CHOICE_BEAD[choice]]);
      pushRecent(c, choice);
      if (choice === "skip" || choice === "hesitate" || choice === "done") {
        setLeft(AUTO_MS);
        setPhase({ k: "reason", key, choice, itemId: c.id });
      } else {
        next();
      }
      void send(c, choice, body);
    },
    [card, touch, next, send, bodyOf, commitSwipe],
  );

  // 右＝ToDo（採る色）、左＝見送る。理由は聞かずに次へ（理由はもともと任意）
  const swipe = useCallback(
    (choice: DeskChoice) => {
      if (!card || phase.k !== "card") return;
      if (card.bodyClipped) return flash("原文未確認。全文を確認するまで判断できません。");
      commitSwipe();
      touch();
      const c = card;
      const body = bodyOf(c, choice, `lw-desk-${uid()}`);
      invalidateDesk();
      setBeads((b) => [...b, CHOICE_BEAD[choice]]);
      pushRecent(c, choice);
      next();
      const timer = window.setTimeout(() => commitRef.current(), UNDO_MS);
      swipeHold.current = { c, choice, body, timer };
      setUndo({ c, choice });
    },
    [card, phase.k, touch, bodyOf, next, commitSwipe],
  );

  // 取り消しの残り秒（4→1）
  useEffect(() => {
    if (!undo) return;
    const t0 = Date.now();
    setUndoLeft(UNDO_MS);
    const iv = window.setInterval(() => setUndoLeft(Math.max(0, UNDO_MS - (Date.now() - t0))), 200);
    return () => window.clearInterval(iv);
  }, [undo]);

  const undoSwipe = useCallback(() => {
    const h = swipeHold.current;
    if (!h) return;
    swipeHold.current = null;
    window.clearTimeout(h.timer);
    setUndo(null);
    // スワイプしたカードは1つ前にあるので、位置を1つ戻せばそのカードに戻る
    setIdx((i) => Math.max(0, i - 1));
    setBeads((b) => b.slice(0, -1));
    setRecent((r) => r.slice(1));
    flash("元に戻しました（まだ何も記録していません）");
  }, []);

  // 画面を離れる・アプリを切り替えるときは、待っている分をすぐ送る（再描画では送らない）
  const commitRef = useRef(commitSwipe);
  commitRef.current = commitSwipe;
  useEffect(() => {
    const flushNow = () => commitRef.current();
    const onHide = () => {
      if (document.visibilityState === "hidden") flushNow();
    };
    document.addEventListener("visibilitychange", onHide);
    window.addEventListener("pagehide", flushNow);
    return () => {
      document.removeEventListener("visibilitychange", onHide);
      window.removeEventListener("pagehide", flushNow);
      flushNow();
    };
  }, []);

  const { dx, bind } = useSwipe({ onRight: () => swipe("todo"), onLeft: () => swipe("skip"), enabled: phase.k === "card" });

  const tag = useCallback(
    async (key: string, choice: DeskChoice, tagKey: string) => {
      const body =
        choice === "hesitate"
          ? { idemKey: key, itemId: card?.id, stayReason: tagKey }
          : { idemKey: key, reasonTags: [tagKey] };
      next();
      try {
        const r = await post("/api/desk/tag", body);
        if (!r.ok && r.status >= 500) throw new Error();
      } catch {
        writeQueue([...readQueue(), { url: "/api/desk/tag", body }]);
        setPending(readQueue().length);
      }
    },
    [next, card],
  );

  // 「この送り手は次回から」（任意）。選ぶと次回から Slack にもデスクにも反映される
  const senderPolicy = useCallback(
    async (itemId: string, key: string, policy: SenderPolicy) => {
      next();
      try {
        const r = await post("/api/desk/sender-policy", { itemId, policy, idemKey: key });
        if (r.ok) flash(`✓ この送り手は次回から「${SENDER_POLICIES[policy]}」`);
        else flash(String(r.json.error || "送り手の設定を保存できませんでした"));
      } catch {
        flash("送り手の設定を保存できませんでした（判断は記録済みです）");
      }
    },
    [next],
  );

  // 理由は任意。5 秒で次へ
  useEffect(() => {
    if (phase.k !== "reason") return;
    const t0 = Date.now();
    const iv = window.setInterval(() => {
      const rest = AUTO_MS - (Date.now() - t0);
      setLeft(Math.max(0, rest));
      if (rest <= 0) {
        window.clearInterval(iv);
        next();
      }
    }, 100);
    return () => window.clearInterval(iv);
  }, [phase, next]);

  // 返信はこのデスクの返信欄で（Jarvis の画面へは飛ばさない）
  const openReply = useCallback(() => {
    if (!card) return;
    if (card.bodyClipped) return flash("原文未確認。全文を確認するまで返信できません。");
    touch();
    setPhase({ k: "reply" });
  }, [card, touch]);

  const onSent = useCallback(
    (message: string) => {
      setBeads((b) => [...b, "take"]);
      const n = (tallyWeek?.total || 0) + beads.length + 1;
      flash(`✓ ${message}・判断ログに記録（今週 ${n} 件）`);
      // 送信は区切りの手応えを中央で見せる（2026-11-20 松野FB「送信しました！をモーションで」）
      logged({ beads: ["take"], label: "送信しました！" });
      next();
    },
    [tallyWeek, beads.length, next],
  );

  // キーボード: 1 返信（採る）・2 見送る・3 迷う・4 ToDo・0 回答不要。理由の画面では 1〜6 でタグ、Enter で飛ばす
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (isTypingTarget(e.target as HTMLElement | null) || e.ctrlKey || e.metaKey || e.altKey || e.isComposing) return;
      if (phase.k === "reason") {
        const tags = phase.choice === "hesitate" ? STAY_TAGS : MAIL_TAGS;
        const n = Number(e.key);
        if (phase.choice !== "done" && n >= 1 && n <= tags.length) void tag(phase.key, phase.choice, tags[n - 1].k);
        if (phase.choice !== "hesitate" && n >= 7 && n <= 9) {
          void senderPolicy(phase.itemId, phase.key, (["hide", "auto_done", "always"] as const)[n - 7]);
        }
        if (e.key === "Enter" || e.key === "Escape") next();
        return;
      }
      if (phase.k === "reply") {
        // 返信欄では数字キーで判断しない（書いている最中の誤操作を防ぐ）
        return;
      }
      if (e.key === "1") openReply();
      if (e.key === "2") void decide("skip");
      if (e.key === "3") void decide("hesitate");
      if (e.key === "4") void decide("todo");
      if (e.key === "0") void decide("done");
      if (e.key === "5") void decide("answered");
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [phase, decide, tag, next, openReply]);

  const remaining = cards ? Math.max(0, cards.length - idx) : 0;
  const total = cards ? cards.length : 0;
  const lead = card ? card.summary || card.bodyLines.filter((l) => l.trim()).slice(0, 4).join(" ") : "";
  const width = typeof window === "undefined" ? 375 : window.innerWidth || 375;
  const past = dx !== 0 && Math.abs(dx) >= swipeNeed(width);
  const ago = useMemo(() => agoLabel(card?.receivedAt || null), [card]);

  return (
    <div className={`desk desk-split${card ? " has-card" : ""}`} onPointerDown={touch}>
      <div className="desk-main">
      <header className="desk-top">
        <div>
          <div className="eyebrow acc">判断デスク・メール</div>
          <strong className="desk-count">
            <b>{cards ? remaining : "…"}</b> 件
          </strong>
        </div>
        <LogJar week={tallyWeek} session={beads} />
      </header>

      {autoClosed.length ? (
        <details className="desk-auto">
          <summary>自動で閉じた {autoClosed.length} 件（直近7日）</summary>
          <ul>
            {autoClosed.map((x) => (
              <li key={x.id}>
                <span>
                  {x.who} <span className="meta">{x.subject}</span>
                </span>
                <button className="ghost" onClick={() => void undoAuto(x.id)}>戻す</button>
              </li>
            ))}
          </ul>
        </details>
      ) : null}

      {pending ? <p className="meta">端末に預かっている判断 {pending} 件（つながったら送ります）</p> : null}
      {error ? <p className="meta" style={{ color: "var(--alert)" }}>{error}</p> : null}

      {!cards && !error ? <Skeleton lines={5} actions={4} /> : null}

      {card && total > 0 ? (
        <div className="desk-progress" aria-label={`${Math.min(idx, total)} / ${total}${capped ? "+" : ""} 件`}>
          <i>
            <u style={{ width: `${(Math.min(idx, total) / total) * 100}%` }} />
          </i>
          <span>
            {Math.min(idx, total)} / {total}
            {capped ? "+" : ""} 件
          </span>
        </div>
      ) : null}

      {cards && !card ? (
        <div className="glass desk-empty">
          <div className="eyebrow acc" style={{ color: "var(--positive)" }}>ALL CLEAR</div>
          <p className="desk-empty-title">今出せる判断は終わりです</p>
          <p className="meta">今日 {beads.length} 件を判断しました。迷ったものは「残り」で次の一手を出します。</p>
          <a className="cta" href="/desk?surface=triage&view=left">残りを見る <Icon name="arrow" size={18} /></a>
        </div>
      ) : null}

      {card ? (
        <div className="swipe-stage">
          {dx ? (
            <div className={`swipe-under ${dx > 0 ? "to-take" : "to-skip"}`} aria-hidden>
              <span style={{ opacity: Math.min(1, Math.abs(dx) / 48) }}>{dx > 0 ? "ToDo に入れる" : "見送る"}</span>
            </div>
          ) : null}
        <article
          className={`glass desk-card swipeable${dx ? ` dragging ${dx > 0 ? "drag-take" : "drag-skip"}` : ""}`}
          key={card.id}
          {...bind}
          style={dx ? { transform: `translateX(${dx}px) rotate(${swipeTilt(dx, width)}deg)` } : undefined}
        >
          <div className="desk-meta">
            <span>{card.who || card.fromEmail}</span>
            {ago ? <span className="mono">{ago}</span> : null}
            {card.postedToSlack ? <span className="pill">Slack</span> : null}
            {card.hesitatedAt ? <span className="pill hes">迷った</span> : null}
          </div>
          <h2 className="desk-subject">{card.subject}</h2>
          {/* スマホだけ: 件名の下に本文の要点（PC は下の元の位置に要約） */}
          {lead ? <p className="desk-lead">{lead}</p> : null}
          {card.draftText ? (
            <div className="desk-chips">
              <span className="chip-ai">AI案：返信（下書きあり）</span>
            </div>
          ) : null}
          {phase.k !== "reply" ? (
            <button type="button" className="desk-more-btn" aria-expanded={showMore} onClick={() => setShowMore((v) => !v)}>
              {showMore ? "閉じる" : "本文をすべて見る"}
            </button>
          ) : null}
          <div className={`desk-more${showMore ? " open" : ""}`}>
          <p className="desk-state">{stateLine(card)}</p>
          {card.history.map((h) => (
            <p key={h} className="desk-history">{h}</p>
          ))}
          {card.summary ? <p className="desk-summary">{card.summary}</p> : null}
          {card.appliedRules.length ? (
            <p className="meta">効いているルール: {card.appliedRules.map((r) => <code key={r}>{r} </code>)}</p>
          ) : null}

          {card.thread.length ? (
            <details className="desk-thread" open={card.thread.some((m) => m.mine)}>
              <summary>
                {card.thread.some((m) => m.mine) ? "あなたが送った前のメール" : "前のやりとり"}（{card.thread.length}通）
              </summary>
              {card.thread.map((m, i) => (
                <div key={i} className={m.mine ? "thread-msg mine" : "thread-msg"}>
                  <div className="thread-who">
                    {m.mine ? "あなた" : "相手"} <span className="mono">{m.at}</span>
                  </div>
                  {m.body.split("\n").map((l, j) => (
                    <p key={j}>{l || " "}</p>
                  ))}
                </div>
              ))}
            </details>
          ) : null}

          {card.bodyFull ? (
            <details className="desk-body" open>
              <summary>メール全文</summary>
              <div className="desk-body-full">
                {card.bodyFull.split("\n").map((l, i) => (
                  <p key={i} className={/^\s*>/.test(l) ? "quoted" : undefined}>{l || " "}</p>
                ))}
              </div>
            </details>
          ) : null}
          {card.bodyClipped ? (
            <p className="meta" role="alert">
              原文未確認（原文なし・途中切れ、または全文の表示上限超過）。全文を確認するまで判断を止めています。{" "}
              <a href={`${dash}/mail/${encodeURIComponent(card.id)}`} target="_blank" rel="noopener noreferrer">Jarvis の詳細</a>
            </p>
          ) : null}

          {phase.k === "reply" ? null : card.draftLines.length ? (
            <div className="desk-draft" aria-label="下書き">
              <div className="eyebrow">下書き</div>
              <ol>
                {card.draftLines.map((l, i) => (
                  <li
                    key={i}
                    className={selLine === i ? "on" : ""}
                    onClick={() => setSelLine(i === selLine ? null : i)}
                  >
                    {l || " "}
                  </li>
                ))}
              </ol>
            </div>
          ) : (
            <p className="meta">下書きはまだありません</p>
          )}
          </div>

          {phase.k === "reply" ? (
            <ReplyComposer card={card} dash={dash} onSent={onSent} onBack={() => setPhase({ k: "card" })} />
          ) : null}
        </article>
        </div>
      ) : null}

      {card && phase.k === "card" ? (
        <p className={`swipe-guide${past ? " past" : ""}`} aria-hidden>
          {past ? (dx > 0 ? "指を離すと ToDo に入ります" : "指を離すと見送ります") : "← 左で見送る　　右で ToDo →"}
        </p>
      ) : null}

      {card ? (
        <>
            {phase.k === "card" ? (
              <div className="desk-actions" aria-label="判断（スマホでは画面の下に固定。カードを右へ＝ToDo・左へ＝見送る）">
                {/* PC では行の枠は無いのと同じ（display: contents）。スマホでは上段3つ・下段2つ */}
                <div className="desk-act-row main">
                  <button className="primary" onClick={openReply} disabled={card.bodyClipped}>
                    <kbd>1</kbd>返信する<small className="desk-act-key">1 採る</small>
                  </button>
                  <button className="d-skip" onClick={() => decide("skip")} disabled={card.bodyClipped}>
                    <kbd>2</kbd>見送る<small className="desk-act-key">2</small>
                  </button>
                  <button className="d-hold" onClick={() => decide("hesitate")}>
                    <kbd>3</kbd>迷う<small className="desk-act-key">3</small>
                  </button>
                </div>
                <div className="desk-act-row sub">
                  <button className="d-take" onClick={() => decide("todo")} disabled={card.bodyClipped}>
                    <kbd>4</kbd>ToDo<span className="m-only">に入れる</span>
                    <small className="desk-act-key">4</small>
                  </button>
                  <button className="ghost" onClick={() => decide("done")} disabled={card.bodyClipped}>
                    <kbd>0</kbd>回答不要<small className="desk-act-key">0</small>
                  </button>
                  <button className="ghost" onClick={() => decide("answered")} disabled={card.bodyClipped} title="別の所でもう返事をした">
                    <kbd>5</kbd>回答済み<small className="desk-act-key">5</small>
                  </button>
                </div>
              </div>
            ) : null}
        </>
      ) : null}

      {card && phase.k === "card" ? (
        <VoicePanel
          target={{ id: card.id, subject: card.subject, line: selLine }}
          onSaved={() => setBeads((b) => [...b, "note"])}
        />
      ) : null}

      {phase.k === "reason" ? (
        <div className="glass desk-reason desk-sheet">
          {phase.choice !== "done" ? (
            <>
              <p>
                {phase.choice === "hesitate" ? "残っている理由は？（任意）" : "見送った理由は？（任意）"}
                <span className="meta"> {Math.ceil(left / 1000)} 秒で次へ</span>
              </p>
              <div className="tags">
                {(phase.choice === "hesitate" ? STAY_TAGS : MAIL_TAGS).map((t, i) => (
                  <button key={t.k} className="tag" onClick={() => void tag(phase.key, phase.choice, t.k)}>
                    <kbd>{i + 1}</kbd>
                    {t.label}
                  </button>
                ))}
              </div>
            </>
          ) : (
            <p>
              回答不要にしました
              <span className="meta"> {Math.ceil(left / 1000)} 秒で次へ</span>
            </p>
          )}
          {phase.choice !== "hesitate" ? (
            <div className="desk-sender">
              <p className="meta">この送り手は次回から（任意）</p>
              <div className="tags">
                {(Object.keys(SENDER_POLICIES) as SenderPolicy[]).map((p, i) => (
                  <button key={p} className="tag" onClick={() => void senderPolicy(phase.itemId, phase.key, p)}>
                    <kbd>{7 + i}</kbd>
                    {SENDER_POLICIES[p]}
                  </button>
                ))}
              </div>
            </div>
          ) : null}
          <div className="desk-timer" style={{ width: `${(left / AUTO_MS) * 100}%` }} />
          <button className="ghost" onClick={next}>理由なしで次へ</button>
        </div>
      ) : null}

      {undo ? (
        <div className="undo-bar" role="status">
          <span title={undo.c.subject}>前のメールを{undo.choice === "todo" ? " ToDo に入れました" : "見送りました"}</span>
          <button onClick={undoSwipe}>取り消す {Math.max(1, Math.ceil(undoLeft / 1000))}秒</button>
          <i className="undo-timer" style={{ animationDuration: `${UNDO_MS}ms` }} />
        </div>
      ) : null}

      {toast ? <div className="desk-toast" role="status">{toast}</div> : null}
      </div>

      {/* PC幅（1100px〜）だけ。判断カードの横で、進み具合が見える */}
      <aside className="desk-side" aria-label="今週の進み具合">
        <section className="side-box">
          <div className="eyebrow">今週のログ</div>
          <LogJar week={tallyWeek} session={beads} large />
        </section>
        <section className="side-box">
          <div className="eyebrow">直近に決めた{recent.length ? ` ${recent.length} 件` : ""}</div>
          {recent.length ? (
            <ul className="side-recent">
              {recent.map((r) => (
                <li key={`${r.itemId}-${r.at}`}>
                  <a href={`/desk?surface=triage&item=${encodeURIComponent(r.itemId)}`}>
                    <i className={`bead ${r.outcome}`} />
                    <span className="side-txt">
                      <span className="side-subj">{r.subject || "（件名なし）"}</span>
                      <span className="side-meta">
                        {RECENT_LABEL[r.outcome] || "ひとこと"}
                        {r.note ? ` ・ ${r.note}` : ""}
                      </span>
                    </span>
                  </a>
                </li>
              ))}
            </ul>
          ) : (
            <p className="meta">判断するとここに並びます</p>
          )}
        </section>
      </aside>
    </div>
  );
}
