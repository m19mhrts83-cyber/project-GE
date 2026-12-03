import { CHANNEL_LABEL, cleanBody, clip, itemText, jstStamp, type CommItem } from "@/lib/commHistory";

/**
 * やり取りのスレッド表示（新しい順・1件ずつ開閉）。
 * /partners/[name]（パートナーのやり取り）と /mail/[id]（業者返信の「この業者とのやり取り」）で共用。
 * 見出しは 5.やり取り.md と同じ「日時｜チャネル｜自分から送信/相手から」。
 */
export default function CommTimeline({ items, openFirst = 3 }: { items: CommItem[]; openFirst?: number }) {
  return (
    <>
      {items.map((it, i) => {
        const body = itemText(it);
        const head = clip(cleanBody(it.summary || it.subject || body).replace(/\s+/g, " "), 90);
        const open = i < openFirst;
        return (
          <details key={it.id} className="card" open={open} style={{ marginBottom: 8 }}>
            <summary>
              <span className="meta">
                {jstStamp(it.occurred_at)}｜{CHANNEL_LABEL[it.channel] || it.channel}｜
                {it.direction === "outbound" ? "自分から送信" : "相手から"}
              </span>{" "}
              {it.channel === "gmail" && it.subject ? <strong>{cleanBody(it.subject)} </strong> : null}
              {open ? null : head}
            </summary>
            <pre style={{ whiteSpace: "pre-wrap", margin: "8px 0 0", fontFamily: "inherit" }}>{body}</pre>
          </details>
        );
      })}
    </>
  );
}
