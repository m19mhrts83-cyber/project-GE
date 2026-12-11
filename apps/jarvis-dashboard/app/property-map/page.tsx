import Shell from "@/components/Shell";
import { createServiceClient } from "@/lib/supabase/admin";
import { formatJstYmdHm } from "@/lib/formatJst";
import muniGeo from "@/data/tokaiMunicipalities.json";
import {
  PRECISION_LABEL,
  PREF_LABEL,
  PRICE_BANDS,
  SCOPE_LABEL,
  TYPE_LABEL,
  VERDICT_LABEL,
  applyFilters,
  bboxOf,
  fitBox,
  countByMuni,
  makeProjection,
  man,
  mapPoints,
  median,
  monthsOf,
  parseFilters,
  pathOf,
  shadeStep,
  type HistoryRow,
  type LatestRow,
  type MuniFeature,
} from "@/lib/propertyMap";

export const dynamic = "force-dynamic";

const FEATURES = (muniGeo as unknown as { features: MuniFeature[] }).features;
const PROJ = makeProjection(FEATURES, 640);
const MUNI_PATHS = FEATURES.map((f) => ({
  code: f.properties.code,
  name: f.properties.name,
  d: pathOf(f.geometry, PROJ),
  box: bboxOf(f.geometry, PROJ),
}));
const SHADE = [0, 0.18, 0.34, 0.55, 0.8];
const VERDICT_COLOR: Record<string, string> = { ask: "var(--accent)", hold: "var(--med)", pass: "var(--muted)" };

const LATEST_COLS =
  "property_id,address_raw,pref_code,pref_name,muni_code,city_name,ward_name,town,block,addr_precision,lat,lon," +
  "property_type,structure,built_ym,land_m2,bldg_m2,scope,scope_is_draft,is_test,first_observed_at,obs_count,observed_at," +
  "asking_price_jpy,verdict,verdict_reason,listing_url";

export default async function PropertyMapPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const sp = await searchParams;
  const f = parseFilters(sp);
  const showAll = sp.view === "all";
  const sb = createServiceClient();
  let rows: LatestRow[] = [];
  let history: HistoryRow[] = [];
  let readError = "";
  if (sb) {
    const [l, h] = await Promise.all([
      sb.from("v_re_prop_latest").select(LATEST_COLS).limit(5000),
      sb
        .from("v_re_prop_history")
        .select("property_id,obs_id,observed_at,kind,asking_price_jpy,price_diff_jpy,verdict,prev_verdict,verdict_reason,field_sources")
        .order("observed_at", { ascending: true })
        .limit(20000),
    ]);
    if (l.error || h.error) readError = (l.error || h.error)?.message || "読めませんでした";
    rows = (l.data || []) as unknown as LatestRow[];
    history = (h.data || []) as unknown as HistoryRow[];
  } else {
    readError = "サーバーの鍵が無いので台帳を読めませんでした";
  }

  const months = monthsOf(history);
  const shown = applyFilters(rows, history, f);
  const counts = countByMuni(shown);
  const maxCount = Math.max(0, ...counts.values());
  const points = mapPoints(shown);
  const histBy = new Map<string, HistoryRow[]>();
  for (const h of history) histBy.set(h.property_id, [...(histBy.get(h.property_id) || []), h]);
  const muniName = new Map(MUNI_PATHS.map((m) => [m.code, m.name]));
  const byMuni = [...counts.entries()]
    .map(([code, n]) => ({
      code,
      name: muniName.get(code) || code,
      n,
      med: median(shown.filter((r) => r.muni_code === code && r.asking_price_jpy != null).map((r) => r.asking_price_jpy as number)),
    }))
    .sort((a, b) => b.n - a.n || a.code.localeCompare(b.code));
  const noPoint = shown.length - points.length;
  // 初期表示は物件（塗った市区町村と点）のある範囲に寄せる。「全体を見る」で東海3県の全体に戻す
  const pointBoxes = points.map((r) => {
    const [x, y] = PROJ.project(Number(r.lon), Number(r.lat));
    return { x, y, w: 0, h: 0 };
  });
  const fit = fitBox([...MUNI_PATHS.filter((m) => counts.has(m.code)).map((m) => m.box), ...pointBoxes], PROJ);
  const vb = !showAll && fit ? fit : { x: 0, y: 0, w: PROJ.width, h: PROJ.height };
  const k = vb.w / PROJ.width; // 寄せた時も点・線の太さを画面上で同じに保つ
  const qs = (extra: Record<string, string>) => {
    const p = new URLSearchParams();
    for (const [key, v] of Object.entries({ ...f, ...extra })) if (v) p.set(key, v);
    const s = p.toString();
    return s ? `/property-map?${s}` : "/property-map";
  };
  const testRows = rows.filter((r) => r.is_test).length;
  const draftScope = rows.some((r) => r.scope_is_draft);

  return (
    <Shell active="/property-map">
      <h1>物件の地図</h1>
      <p className="sub">
        一次調査の記録を、市区町村と調査の月で比べる画面です。市区町村の色は件数。点は番地まで分かる物件だけで、町名・丁目止まりは点にしません。
        価格・判定はその物件の最新の調査の値です。読むだけの画面です。
      </p>
      {testRows ? (
        <p className="meta">いまは試しの {testRows} 件（deals から写した分・試しの印つき）だけが入っています。</p>
      ) : null}
      {draftScope ? (
        <p className="meta">対象／参考は買付の対象エリアの一覧（下書き・松野さんの確認待ち）から出しています。一覧の外は参考です。</p>
      ) : null}
      {readError ? <p className="meta">台帳を読めませんでした：{readError}</p> : null}

      <form method="get" className="card" style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "end" }}>
        <Select name="pref" label="都道府県" value={f.pref} options={Object.entries(PREF_LABEL)} />
        <Select name="month" label="調査月" value={f.month} options={months.map((m) => [m, m.replace("-", "年") + "月"])} />
        <Select name="price" label="価格帯" value={f.price} options={PRICE_BANDS.map((b) => [b.key, b.label])} />
        <Select name="verdict" label="判定" value={f.verdict} options={Object.entries(VERDICT_LABEL)} />
        <Select name="type" label="種別" value={f.type} options={Object.entries(TYPE_LABEL)} />
        <Select name="scope" label="対象／参考" value={f.scope} options={Object.entries(SCOPE_LABEL)} />
        {showAll ? <input type="hidden" name="view" value="all" /> : null}
        <button type="submit" className="btn">絞り込む</button>
        <a href="/property-map" className="meta">解除</a>
      </form>

      <section className="card">
        <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "baseline", justifyContent: "space-between", margin: "0 0 8px" }}>
          <p className="meta" style={{ margin: 0 }}>
            {shown.length} 件（全 {rows.length} 件）・点 {points.length} 件・点にしない {noPoint} 件（番地なし・番地が一致しない）
          </p>
          {fit ? (
            showAll ? (
              <a className="btn" href={qs({})}>物件のある範囲に寄せる</a>
            ) : (
              <a className="btn" href={qs({ view: "all" })}>全体を見る</a>
            )
          ) : null}
        </div>
        <svg
          viewBox={`${vb.x.toFixed(1)} ${vb.y.toFixed(1)} ${vb.w.toFixed(1)} ${vb.h.toFixed(1)}`}
          role="img"
          aria-label={`愛知・岐阜・三重の市区町村の地図。${shown.length}件`}
          style={{ width: "100%", height: "auto", maxHeight: "70vh", display: "block" }}
        >
          {MUNI_PATHS.map((m) => {
            const n = counts.get(m.code) || 0;
            const step = shadeStep(n, maxCount);
            return (
              <path
                key={m.code}
                d={m.d}
                fill={step ? "var(--accent)" : "var(--card)"}
                fillOpacity={step ? SHADE[step] : 1}
                stroke="var(--line)"
                strokeWidth={0.6 * k}
              >
                <title>{`${m.name}：${n} 件`}</title>
              </path>
            );
          })}
          {points.map((r) => {
            const [x, y] = PROJ.project(Number(r.lon), Number(r.lat));
            const c = VERDICT_COLOR[r.verdict || ""] || "var(--ink)";
            return (
              <circle
                key={r.property_id}
                cx={x}
                cy={y}
                r={4.5 * k}
                fill={r.scope === "target" ? c : "var(--card)"}
                stroke={c}
                strokeWidth={2 * k}
              >
                <title>{`${r.city_name ?? ""}${r.ward_name ?? ""}${r.town ?? ""}：${man(r.asking_price_jpy)}・${VERDICT_LABEL[r.verdict || ""] ?? "—"}`}</title>
              </circle>
            );
          })}
        </svg>
        <p className="meta" style={{ margin: "8px 0 0" }}>
          色の濃さ＝件数（最大 {maxCount} 件）。点の色：
          <span style={{ color: "var(--accent)" }}>● 聞く</span>
          <span style={{ color: "var(--med)" }}>● 保留</span>
          <span style={{ color: "var(--muted)" }}>● 見送り</span>　○＝参考（買付の対象エリアの一覧の外）・未判定
        </p>
        <p className="meta" style={{ margin: "4px 0 0", fontSize: 11 }}>
          出典：国土数値情報（行政区域データ・2025年）（国土交通省）を加工して作成。座標は国土地理院の住所検索で番地まで一致した物件だけ。
        </p>
      </section>

      <h2>市区町村ごと（{byMuni.length}）</h2>
      <section className="card" style={{ overflowX: "auto" }}>
        <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 14 }}>
          <thead>
            <tr>
              <Th>市区町村</Th>
              <Th right>件数</Th>
              <Th right>売出価格の中央値</Th>
            </tr>
          </thead>
          <tbody>
            {byMuni.map((m) => (
              <tr key={m.code}>
                <Td>{m.name}</Td>
                <Td right>{m.n}</Td>
                <Td right>{man(m.med)}</Td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <h2>物件（{shown.length}）</h2>
      {shown
        .slice()
        .sort((a, b) => String(b.observed_at).localeCompare(String(a.observed_at)))
        .map((r) => {
          const hs = histBy.get(r.property_id) || [];
          return (
            <section key={r.property_id} className="card">
              <header className="cursor-usage-head">
                <p className="cursor-usage-plan">
                  {r.city_name}
                  {r.ward_name}
                  {r.town ? ` ${r.town}` : ""}
                </p>
                <span className="cursor-usage-badge">{VERDICT_LABEL[r.verdict || ""] ?? "判定なし"}</span>
              </header>
              <p className="meta" style={{ margin: "4px 0" }}>
                {[
                  TYPE_LABEL[r.property_type] || r.property_type,
                  man(r.asking_price_jpy),
                  PRECISION_LABEL[r.addr_precision],
                  r.scope !== "target" ? SCOPE_LABEL[r.scope] : null,
                  r.observed_at ? `最終の調査 ${formatJstYmdHm(r.observed_at)}` : null,
                  `調査 ${r.obs_count} 回`,
                ]
                  .filter(Boolean)
                  .join(" · ")}
              </p>
              {r.verdict_reason ? <p style={{ margin: "4px 0" }}>{r.verdict_reason}</p> : null}
              <details>
                <summary className="meta">調査の履歴と出典（{hs.length}）</summary>
                <ul style={{ margin: "6px 0 0", paddingLeft: 18 }}>
                  {hs.map((h) => {
                    const ps = h.field_sources?.asking_price_jpy;
                    return (
                      <li key={h.obs_id} className="meta">
                        {formatJstYmdHm(h.observed_at)}・{man(h.asking_price_jpy)}
                        {h.price_diff_jpy ? `（${h.price_diff_jpy > 0 ? "+" : ""}${man(h.price_diff_jpy)}）` : ""}・
                        {VERDICT_LABEL[h.verdict] ?? h.verdict}
                        {h.prev_verdict && h.prev_verdict !== h.verdict ? `（前回 ${VERDICT_LABEL[h.prev_verdict] ?? h.prev_verdict}）` : ""}
                        {ps?.deal_id ? `・出典 deals ${ps.deal_id.slice(0, 8)} の ${ps.column}` : ""}
                      </li>
                    );
                  })}
                </ul>
                {r.listing_url ? (
                  <p className="meta" style={{ margin: "6px 0 0" }}>
                    <a href={r.listing_url} target="_blank" rel="noreferrer">
                      掲載ページ
                    </a>
                  </p>
                ) : null}
              </details>
            </section>
          );
        })}
    </Shell>
  );
}

function Select({ name, label, value, options }: { name: string; label: string; value: string; options: [string, string][] }) {
  return (
    <label className="meta" style={{ display: "flex", flexDirection: "column", gap: 2 }}>
      {label}
      <select name={name} defaultValue={value}>
        <option value="">すべて</option>
        {options.map(([v, l]) => (
          <option key={v} value={v}>
            {l}
          </option>
        ))}
      </select>
    </label>
  );
}

function Th({ children, right }: { children: React.ReactNode; right?: boolean }) {
  return (
    <th style={{ textAlign: right ? "right" : "left", borderBottom: "1px solid var(--line)", padding: "4px 6px" }}>{children}</th>
  );
}

function Td({ children, right }: { children: React.ReactNode; right?: boolean }) {
  return <td style={{ textAlign: right ? "right" : "left", borderBottom: "1px solid var(--line)", padding: "4px 6px" }}>{children}</td>;
}
