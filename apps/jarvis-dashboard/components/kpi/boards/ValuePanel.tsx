import { VALUE_STAGES, STAGE_LABEL, valueCurrent, valueText, valueGoal, valueBefore, type ValueRow } from '@/lib/kpiValue';
import { StatusDot, WhoTag, DueTag } from './BoardParts';
export default function ValuePanel({rows}:{rows:ValueRow[]|null}) {
  const current=valueCurrent(rows);
  return <section aria-label="株・バリュー投資の段と条件">
    <nav className="kb-value-stages" aria-label="段の並び">{VALUE_STAGES.map(s=><span key={s} aria-current={s===current?'step':undefined}>{s} {STAGE_LABEL[s]}{s===current?'（今）':''}</span>)}</nav>
    {!rows?<p className="kb-empty">元なし。担当が記録の接続を確認します。</p>:VALUE_STAGES.map(s=><section className="kb-list" key={s} id={`value-${s}`}>
      <h2>{s} {STAGE_LABEL[s]}</h2>
      {rows.filter(r=>r.stage===s).map(r=>{const before=valueBefore(r,rows);return <div className="kb-value-row" key={r.metric_key}>
        <div><StatusDot sig={r.signal}/><strong>{r.label}</strong><p>{r.is_gate ? `${valueGoal(r)}。` : ""}{before?.detail ?? r.note}</p><WhoTag who={r.owner}/><DueTag due={{text:r.due_label,over:false}}/></div>
        <strong className="kb-value-number">{before?.value ?? valueText(r)}</strong>
      </div>;})}
    </section>)}
  </section>;
}
