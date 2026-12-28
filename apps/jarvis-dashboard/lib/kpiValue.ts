/** Value pipeline projection. Gate definitions and values come from one earnings view. */
import type { KpiCard, KpiSignal, KpiState } from './kpi.ts';
import type { Ban, TurnItem } from './kpiBoards.ts';
export type ValueStage = 'R0' | 'R1' | 'R2' | 'R3' | 'R4';
export type ValueRow = {
  metric_key: string; stage: ValueStage; label: string; value: number | null;
  unit: string; goal: number | null; signal: KpiSignal; is_gate: boolean;
  owner: string; due_label: string; note: string; observed_at: string | null;
  current_stage: ValueStage; transition_decided: boolean;
};
export const VALUE_STAGES: ValueStage[] = ['R0','R1','R2','R3','R4'];
export const STAGE_LABEL: Record<ValueStage,string> = {R0:'土台',R1:'全社のふるい',R2:'仮の売買',R3:'合格線',R4:'本番'};
const FLAGS: Record<string,[string,string]> = {mirror_equal:['不一致','一致'],price_source:['なし','あり（12週遅れ）'],exclusion_test:['未合格','合格'],owner_approval:['未決','進む'],surplus:['なし','あり']};
/** 実売買は R4 で始める。その前の0件は「止まっている」ではなく「まだ始めていない」 */
export const valueText = (r: ValueRow) => r.value == null ? '元なし' : r.metric_key==='live_trades'&&r.value===0&&r.current_stage!=='R4' ? '0件（開始前）' : FLAGS[r.metric_key] && (r.value===0||r.value===1) ? FLAGS[r.metric_key][r.value] : `${r.value.toLocaleString('ja-JP')}${r.unit}`;
export const valueGoal = (r: ValueRow) => r.goal == null ? (r.value == null ? '合格線は元なし' : '合格線は未定（今は数だけ見る）') : r.unit ? `合格線 ${r.goal}${r.unit}` : '条件を満たすこと';
export function valueCurrent(rows: ValueRow[] | null): ValueStage | null {
  if (!rows?.length || rows.some(r => r.current_stage !== rows[0].current_stage)) return null;
  return rows[0].current_stage;
}
export function valueGates(rows: ValueRow[] | null) {
  const current=valueCurrent(rows);
  const gates=(rows??[]).filter(r=>r.stage===current&&r.is_gate);
  return {current,gates,green:gates.filter(r=>r.signal==='green').length};
}
export function valueConclusion(rows: ValueRow[] | null): string {
  const {current,gates,green}=valueGates(rows);
  if (!current) return '株・バリュー投資の記録は元なし。担当が接続を確認します。';
  return `${current} ${STAGE_LABEL[current]}。合格線 ${green}/${gates.length}。${gates.length&&green===gates.length?'次の段へ進むかは本人が決めます。':'担当が記録と未達の条件を整えています。'}`;
}
export function valueBans(rows: ValueRow[] | null): Ban[] {
  const {current,gates,green}=valueGates(rows);
  const companies=rows?.find(r=>r.metric_key==='companies_ingested');
  const total=rows?.find(r=>r.metric_key==='listed_total');
  return [
    {label:'今の段',value:current??'元なし',unit:'',sig:'none',note:current?STAGE_LABEL[current]:null},
    {label:'今の段の合格線の🟢',value:current?`${green}/${gates.length}`:'元なし',unit:'個',sig:'none',note:'段は自動で進めない'},
    {label:'ふるいに乗った会社',value:companies?.value==null?'元なし':total?.value==null?String(companies.value):`${companies.value}/${total.value}`,unit:'社',sig:'none',note:total?.value==null?'財務を取り込めた観察対象。物差しは除く':'財務を取り込めた会社／ふるいの分母。除外と物差しは除く'},
  ].map(r=>({...r,sig:r.sig as KpiSignal,spark:[],goal:null,href:'/kpi/all#value'}));
}
export function valueTurnItems(rows: ValueRow[] | null): TurnItem[] {
  const {current,gates,green}=valueGates(rows);
  const common={board:'value' as const,href:'/kpi?b=value',action:'条件を見る',due:null};
  const out: TurnItem[]=(rows??[]).filter(r=>r.signal==='red'||r.signal==='yellow').map(r=>({
    ...common,id:`value:${r.metric_key}`,title:r.label,detail:r.note,value:valueText(r),sig:r.signal,
    turn:'tantou',who:r.owner,due:{text:r.due_label,over:false},
  }));
  // One stable question per stage; the explicit stage/decision record suppresses it
  // after a decision. Rendering never inserts or updates a database record.
  if (current&&current!=='R4'&&gates.length&&green===gates.length&&!gates.some(r=>r.transition_decided))
    out.push({...common,id:`value:advance:${current}`,title:`${current}の次の段へ進めるか`,detail:'合格線がすべて🟢。段を進める判断をお願いします。',value:`${green}/${gates.length}`,sig:'yellow',turn:'owner',who:'松野さん'});
  return out;
}
/** 実売買が始まるまで数える物が無い行と、R4へ進んだ上で値が出るのに要る物 */
const BEFORE_LIVE: Record<string,string> = {
  live_benchmark_diff:'約定の記録・比べる計算をつなぐ',
  rule_breaks:'損切りの線の記録・終値と比べる計算',
};
/**
 * まだ数える物が始まっていない行（元データが無いのが正しい）。「未接続」と分け、何がそろえば値が出るかを返す。
 * 段と実売買の件数の両方で確かめる。件数が読めない・古い（赤）・1件でもある時は null＝従来どおり「未接続」。
 */
export function valueBefore(r: ValueRow, rows: ValueRow[] | null): { value: string; detail: string; freshness: string } | null {
  const needs=BEFORE_LIVE[r.metric_key];
  if (!needs||r.value!=null) return null;
  const current=valueCurrent(rows);
  const trades=rows?.find(x=>x.metric_key==='live_trades');
  if (!current||current==='R4'||trades?.value!==0||trades.signal==='red') return null;
  return {
    value:'開始前（R4から）',
    detail:`今は${current}（${STAGE_LABEL[current]}）・実売買0件。R4へ進む・${needs}、の3つがそろうと出る（日付は未定）`,
    freshness:'まだ無い（開始前）',
  };
}
/** 色が none の行は2通り: 値が無い＝未接続、値はあるが合格線が無い＝目標は未定（draft）。未接続と混ぜない */
export function valueState(r: ValueRow): KpiState {
  if (r.signal==='none') return r.value!=null&&r.goal==null?'draft':'unconnected';
  return r.signal==='green'?'ok':'behind';
}
export function valueCards(rows: ValueRow[] | null): KpiCard[] {
  return (rows??[{metric_key:"source",stage:"R0",label:"株・バリュー投資",value:null,unit:"",goal:null,signal:"none",is_gate:false,owner:"担当",due_label:"毎朝",note:"記録の接続を確認中",observed_at:null,current_stage:"R0",transition_decided:false} as ValueRow]).map(r=>{const before=valueBefore(r,rows);return {id:`value_${r.metric_key}`,name:r.label,value:before?.value??valueText(r),num:r.value,unit:r.unit,goal:r.goal,projectionSignal:r.signal,
    detail:before?.detail??r.note,target:before&&r.goal==null?'合格線は未定':valueGoal(r),state:before?'before':valueState(r),
    delta:null,spark:[],freshness:before?.freshness??r.observed_at??'元なし',source:'earnings.kpi_value_pipeline',definition:`${r.stage}・${r.note}`,href:'/kpi?b=value'};});
}
