import test from 'node:test';
import assert from 'node:assert/strict';
import {kpiSignal} from '../lib/kpi.ts';
import {valueTurnItems,valueConclusion,valueBans,valueCards,valueText,valueGoal} from '../lib/kpiValue.ts';
import {turnItems,tabCounts,phoneDigest,boardBans,BOARDS} from '../lib/kpiBoards.ts';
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
