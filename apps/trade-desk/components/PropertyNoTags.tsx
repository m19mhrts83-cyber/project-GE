import { tagText, type TagView } from "@/lib/propertyNumberTags";

/**
 * 物件の番号の札（ミッション013・アイテム861）。星取表のカード・取引の行・引き出しで同じ見た目にする。
 * 物件の番号（実線）・元の番号・番号保留（点線）・行の状態（見送りは塗り）を別の札にして、見た目で分ける。
 * 表の行の番号（#）とは別の物。
 */
export default function PropertyNoTags({ view, status }: { view: TagView; /** 行の状態（「見送り」など）。番号保留とは別の札 */ status?: string | null }) {
  return (
    <span className="pn-tags" title={tagText(view)}>
      {view.nos.map((no) => (
        <span key={no} className="pn-tag pn-no">
          物件の番号 <b>{no}</b>
        </span>
      ))}
      {view.origins.map((o) => (
        <span key={o} className="pn-tag pn-origin">
          元の番号 <b>{o}</b>
        </span>
      ))}
      {view.state === "hold" ? (
        <>
          <span className="pn-tag pn-hold">{view.holdLabel}</span>
          <span className="pn-tag pn-id">行 {view.holdIds.join("・")}</span>
        </>
      ) : null}
      {view.state === "none" ? <span className="pn-tag pn-none">番号なし</span> : null}
      {view.state === "unread" ? <span className="pn-tag pn-unread">番号を読めませんでした</span> : null}
      {status ? <span className={`pn-tag ${status === "見送り" ? "pn-decision" : "pn-status"}`}>状態 {status}</span> : null}
    </span>
  );
}
