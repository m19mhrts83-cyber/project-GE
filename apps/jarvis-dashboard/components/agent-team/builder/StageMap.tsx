import { STAGE_PATH, stageOf } from "@/lib/agentStages";

/**
 * 段階の地図（社員ページ・2026-12-06）: 候補→設計中→製作中→運用確認→運用 の中で今どこか、
 * 次へ進む条件、工程の進み具合（例「13工程中 試運転5」）を1枚で見せる。正の表は config/agent_stages.json。
 */
export default function StageMap({ status, progress }: { status: string; progress?: string }) {
  const cur = stageOf(status);
  const stopped = cur?.key === "停止";
  const idx = cur ? STAGE_PATH.findIndex((s) => s.key === cur.key) : -1;
  return (
    <section className="ap-stagemap" aria-label="段階の地図">
      <ol className="ap-stagemap-path">
        {STAGE_PATH.map((s, k) => {
          const state = k < idx ? "is-past" : k === idx ? "is-now" : "is-next";
          return (
            <li key={s.key} className={`ap-stagemap-step ap-stagemap-${s.tone} ${state}`} aria-current={k === idx ? "step" : undefined}>
              <span className="ap-stagemap-icon" aria-hidden="true">
                {s.icon}
              </span>
              <span className="ap-stagemap-name">{s.key}</span>
              <span className="ap-stagemap-iketomo">{s.iketomo}</span>
            </li>
          );
        })}
      </ol>
      <p className="ap-stagemap-now">
        {stopped ? (
          <>
            <b>⛔ 停止</b>（止めている）。再開する時は registry の status を戻す
          </>
        ) : cur ? (
          <>
            いま <b>{cur.icon} {cur.key}</b>
            {cur.next ? (
              <>
                ・次へ進む条件: <span className="ap-stagemap-cond">{cur.next}</span>
              </>
            ) : (
              "・いちばん先の段階"
            )}
          </>
        ) : (
          <>段階が読めません（登録: {status || "未記入"}）</>
        )}
        {progress ? <span className="ap-stagemap-progress">工程: {progress}</span> : null}
      </p>
    </section>
  );
}
