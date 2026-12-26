import Shell from "@/components/Shell";
import BoardTabs, { BOARD_STOPS } from "@/components/kpi/boards/BoardTabs";
import KeyBoard from "@/components/kpi/boards/KeyBoard";
import { KEY_BOARD_LABEL, KEY_BOARD_STALE_MIN, KEY_BOARD_SYNC_KEY, KEY_MARK, STALL_DAYS, keyBoardFresh, keyCounts, keyViews, parseKeyBoard } from "@/lib/kpiKeyBoard";
import { createServiceClient } from "@/lib/supabase/admin";
import { createClient } from "@/lib/supabase/server";

export const dynamic = "force-dynamic";

/**
 * KPI ボードのキー盤（直し v2 の 4段目・アイテム592）: 依頼（Orca のアイテム）を探して開く専用の1枚。
 * 元は Mac が5分おきに写す sync_meta `kpi_key_board`（scripts/request_deck_export.py --push）。ここでは読むだけで、何も書かない。
 * 入口は「要対応」（/kpi）のまま。
 */
export default async function KpiKeyBoardPage() {
  const sb = createServiceClient() || (await createClient());
  const res = await sb.from("sync_meta").select("value").eq("key", KEY_BOARD_SYNC_KEY).maybeSingle();
  const now = Date.now();
  const payload = res.error ? null : parseKeyBoard(res.data?.value);
  const keys = payload ? keyViews(payload, now) : [];
  const n = keyCounts(keys);
  const fresh = payload ? keyBoardFresh(payload.generated_at_ms, now) : null;
  return (
    <Shell active="/kpi">
      <div className="kpi-page kb">
        <header className="kb-head">
          <h1>KPI</h1>
          <BoardTabs current="keys" />
          <span className="kb-updated">
            {fresh ? fresh.text : "未取得"}
            {fresh?.stale ? <b className="kk-stale">古い</b> : null}
          </span>
        </header>
        <p className="kb-conclusion">
          <span className="kb-ask">どの依頼が、今どうなっているか（{KEY_BOARD_LABEL}は、探して開くだけの枚）</span>
          {payload
            ? `開いている依頼 ${n.all}件。松野さんの番 ${n.owner}件・止まっている ${n.stalled}件・工兵が動いている ${n.working}件。`
            : res.error
              ? "依頼の写しを読めませんでした。"
              : "依頼の写しがまだ届いていません。"}
        </p>
        {fresh?.stale ? (
          <p className="kb-fresh" role="note">
            <span className="kb-fresh-group is-stale">
              <b>古い</b>
              Mac からの写しが {KEY_BOARD_STALE_MIN}分より前で止まっています。下の印は {fresh.text} の物です。
            </span>
          </p>
        ) : null}
        {payload ? (
          <KeyBoard keys={keys} boards={BOARD_STOPS} />
        ) : (
          <p className="kb-empty">
            未取得。Mac の依頼デッキの書き出し（5分おき）が、依頼の番号・短い題・状態をここへ写します。写しが届くと、ここに1依頼＝1キーで並びます。
          </p>
        )}
        <p className="kb-foot">
          縁の色と文字: {(["owner", "stalled", "working", "planned"] as const).map((m) => `${KEY_MARK[m].word}＝${KEY_MARK[m].label}`).join("／")}。「止まっている」＝待ちでも松野さんの番でもない依頼で、最後の動きから {STALL_DAYS}日を越えた物。「待ち」（起こす仕組みが付いている待ち）は良好、「先送り中」は未定に入れています。キーは開くだけで、何も書き込みません。
        </p>
      </div>
    </Shell>
  );
}
