import test from 'node:test';
import assert from 'node:assert/strict';
import {kpiSignal} from '../lib/kpi.ts';
import {valueTurnItems,valueConclusion,valueBans,valueCards,valueText,valueGoal,valueBefore} from '../lib/kpiValue.ts';
import {turnItems,tabCounts,phoneDigest,boardBans,BOARDS,freshFlag,tileGroups} from '../lib/kpiBoards.ts';
const row=(key,o={})=>({metric_key:key,stage:'R0',label:key,value:1,unit:'',goal:1,signal:'green',is_gate:true,owner:'担当',due_label:'毎日',note:'synthetic',observed_at:'2020-01-01',current_stage:'R0',transition_decided:false,...o});
test('all green yields one stable transition, never one per metric or stage',()=>{
 const rows=[row('a'),row('b'),row('future',{stage:'R1'})];
 const items=valueTurnItems(rows);assert.equal(items.length,1);assert.equal(items[0].id,'value:advance:R0');
 assert.deepEqual(items,valueTurnItems(rows));
 assert.equal(valueTurnItems(rows.map(r=>({...r,transition_decided:true}))).length,0);
 assert.equal(valueTurnItems([row('a',{signal:'none',value:null})]).filter(r=>r.turn==='owner').length,0);
});
test('red and stale belong to the 담당; surplus has no source; no invented zero',()=>{
 const rows=[row('a',{signal:'red'}),row('surplus',{stage:'R4',signal:'none',value:null})];
 assert.ok(valueTurnItems(rows).every(r=>r.turn==='tantou'));
 assert.equal(valueBans(null)[0].value,'元なし');assert.match(valueConclusion(null),/元なし/);
 assert.equal(valueCards(rows)[1].state,'unconnected');
 assert.equal(kpiSignal(valueCards(rows)[0]),'red');
 const items=turnItems([],{value:rows});assert.equal(tabCounts(items).value,0);
 assert.equal(phoneDigest('value',items,boardBans('value',[],items,{value:rows})).counts[1].n,1);
 assert.equal(BOARDS.find(b=>b.id==='value').key,'0');
});
test('conflicting manual stage settings fail closed',()=>{
 assert.match(valueConclusion([row('a'),row('b',{current_stage:'R1'})]),/元なし/);
 assert.equal(valueTurnItems([row('a',{current_stage:'R4',stage:'R4'})]).length,0);
});

test('binary evidence is shown as its meaning and thresholds come from the view',()=>{
 assert.equal(valueText(row('mirror_equal')),'一致');
 assert.equal(valueText(row('price_source',{value:0})),'なし');assert.equal(valueText(row('price_source',{value:1})),'あり（12週遅れ）');
 assert.equal(valueGoal(row('days',{goal:17,unit:'日'})),'合格線 17日');
});

test('値はあるが合格線が無い行は「目標は未定」。値が無い行だけ「未接続」（アイテム589）',()=>{
 const [pending,empty,stale]=valueCards([
  row('daily_pending',{value:20,unit:'件',goal:null,signal:'none',is_gate:false}),
  row('max_drawdown',{value:null,unit:'%',goal:null,signal:'none',is_gate:false}),
  row('listed_total',{value:5,unit:'社',goal:null,signal:'red',is_gate:false}),
 ]);
 assert.equal(pending.state,'draft');assert.equal(kpiSignal(pending),'none');
 assert.equal(pending.target,'合格線は未定（今は数だけ見る）');assert.equal(freshFlag(pending),null);
 assert.equal(tileGroups([pending])[0].tiles[0].value,'20件');
 assert.equal(empty.state,'unconnected');assert.equal(empty.target,'合格線は元なし');assert.equal(freshFlag(empty),'missing');
 // 合格線が無くても、記録が古くて view が赤にした行は赤のまま
 assert.equal(stale.state,'behind');assert.equal(kpiSignal(stale),'red');
});

test('実売買の0件は R4 の前だけ「開始前」。記録が読めない時は元なしのまま（アイテム589）',()=>{
 const live=o=>row('live_trades',{stage:'R4',value:0,unit:'件',goal:null,signal:'none',is_gate:false,...o});
 const [card]=valueCards([live()]);
 assert.equal(card.value,'0件（開始前）');assert.equal(card.state,'draft');assert.equal(kpiSignal(card),'none');
 assert.equal(valueText(live({current_stage:'R4'})),'0件');assert.equal(valueText(live({value:2})),'2件');
 assert.equal(valueText(live({value:null})),'元なし');
});

test('実売買と物差しの差は、R4の前で実売買が0件の時だけ「段階前」。それ以外の値なしは未接続のまま（アイテム589）',()=>{
 const diff=o=>row('live_benchmark_diff',{stage:'R4',value:null,unit:'ポイント',goal:null,signal:'none',is_gate:false,observed_at:null,...o});
 const trades=o=>row('live_trades',{stage:'R4',value:0,unit:'件',goal:null,signal:'none',is_gate:false,...o});
 const card=rows=>valueCards(rows).find(c=>c.id==='value_live_benchmark_diff');
 const c=card([diff(),trades()]);
 assert.equal(c.state,'before');assert.equal(c.value,'開始前（R4から）');assert.equal(c.num,null);assert.equal(kpiSignal(c),'none');
 assert.match(c.detail,/今はR0（土台）・実売買0件/);assert.ok(c.detail.length<=70); // 70字を超えると /kpi/all で折りたたまれる
 assert.equal(c.target,'合格線は未定');
 assert.equal(freshFlag(c),null);assert.equal(tileGroups([c])[0].tiles[0].value,'開始前（R4から）');
 // 始まった後・約定がある・件数が読めない／古い・段が食い違う時は、つなぎ忘れや故障を隠さない
 for(const rows of [
  [diff({current_stage:'R4'}),trades({current_stage:'R4'})],
  [diff(),trades({value:1})],[diff(),trades({value:null})],[diff(),trades({signal:'red'})],[diff()],
  [diff(),trades({current_stage:'R1'})],
 ]) assert.equal(card(rows).state,'unconnected');
 assert.equal(card([diff({value:-1.5}),trades()]).value,'-1.5ポイント');
 assert.equal(valueBefore(row('surplus',{value:null}),[trades()]),null);
});

test('損切りの線を破った回数は、実売買が始まる前だけ「段階前」。0件とも🟢とも出さない（アイテム589）',()=>{
 const breaks=o=>row('rule_breaks',{stage:'R4',value:null,unit:'件',goal:0,signal:'none',observed_at:null,...o});
 const trades=o=>row('live_trades',{stage:'R4',value:0,unit:'件',goal:null,signal:'none',is_gate:false,...o});
 const card=rows=>valueCards(rows).find(c=>c.id==='value_rule_breaks');
 const c=card([breaks(),trades()]);
 assert.equal(c.state,'before');assert.equal(c.value,'開始前（R4から）');assert.equal(c.num,null);assert.equal(kpiSignal(c),'none');
 assert.match(c.detail,/損切りの線の記録/);assert.ok(c.detail.length<=70);
 assert.equal(c.target,'合格線 0件');assert.equal(freshFlag(c),null);
 for(const rows of [
  [breaks({current_stage:'R4'}),trades({current_stage:'R4'})],
  [breaks(),trades({value:1})],[breaks(),trades({value:null})],[breaks(),trades({signal:'red'})],[breaks()],
 ]){assert.equal(card(rows).state,'unconnected');assert.equal(card(rows).value,'元なし');}
 // 実測が入ったら、段に関係なくその値と色を出す
 assert.equal(card([breaks({value:0,signal:'green'}),trades()]).value,'0件');
 assert.equal(card([breaks({value:1,signal:'red'}),trades()]).state,'behind');
});
