-- 仮の売買（実発注なし）の資金を 10万円 → 100万円 に変更する SQL（2027-01-03 決定・アイテム470）
--
-- 重要:
-- - このファイルは PR マージと Mac の /Users/matsunomasaharu2/git-repos 更新のあとで、確認してから手動実行する。
-- - 変えるのは id = 'paper' と mode = 'paper' だけ。live の行は一切触らない。
-- - 実行前に下の「事前確認」SELECT を回し、open 建玉が 0 件・paper の現行値が想定どおりか確かめること。
--
-- ===== 事前確認（読み取りのみ） =====
-- select id, tranche, capital_jpy, peak_equity, current_equity, drawdown_pct, kill_switch, updated_at
--   from public.trade_risk_state
--  order by id;
--
-- select count(*) as open_paper_positions
--   from public.trade_positions
--  where mode = 'paper' and status = 'open';
--
-- select count(*) as total_rows,
--        count(*) filter (where payload->>'capital_jpy' is null) as missing_capital_rows
--   from public.trade_daily_pnl
--  where mode = 'paper';

begin;

-- 1) 既存の仮の売買の日次記録（まだ payload.capital_jpy が無い行）に、変更前の元手 100,000円を記録する。
--    これにより成績表（paperScorecard.ts）で:
--    - 試行前（2026-12-11 以前）の参考成績が旧元手 100,000円基準のまま変わらない
--    - 10万円→100万円の差額 90万円が利益や下げ幅の異常として出ない
--    すでに payload.capital_jpy がある行（1,000,000円記録済みの行など）は上書きしない。
update public.trade_daily_pnl
   set payload = coalesce(payload, '{}'::jsonb) || '{"capital_jpy": 100000}'::jsonb
 where mode = 'paper'
   and payload->>'capital_jpy' is null;

-- 2) trade_risk_state の id = 'paper' だけを更新する（id = 'live' は触らない）。
--    実現損益（mode='paper'・status='closed' の合計）を 1,000,000円に加えた額を現在評価額にし、
--    peak_equity と drawdown_pct を新元手基準で整合させる。
with realized as (
  select coalesce(sum(realized_pnl), 0)::numeric as realized_all
    from public.trade_positions
   where mode = 'paper'
     and status = 'closed'
),
next_vals as (
  select
    1000000::numeric as new_capital,
    (1000000::numeric + realized_all) as new_equity,
    greatest(1000000::numeric, 1000000::numeric + realized_all) as new_peak
  from realized
)
update public.trade_risk_state r
   set capital_jpy = n.new_capital,
       peak_equity = n.new_peak,
       current_equity = n.new_equity,
       drawdown_pct = case
         when n.new_peak > 0 then greatest(0, (n.new_peak - n.new_equity) / n.new_peak)
         else 0
       end,
       updated_at = now()
  from next_vals n
 where r.id = 'paper';

commit;

-- ===== 事後確認（読み取りのみ） =====
-- select id, tranche, capital_jpy, peak_equity, current_equity, drawdown_pct, kill_switch, updated_at
--   from public.trade_risk_state
--  order by id;
-- 期待値:
-- - id='paper': capital_jpy=1000000, peak_equity=1000000, current_equity=1000000+実現損益合計, drawdown_pct=約0.0012
-- - id='live' : 変更前と完全一致（capital_jpy=100000）
--
-- select payload->>'capital_jpy' as cap, count(*)
--   from public.trade_daily_pnl
--  where mode = 'paper'
--  group by 1
--  order by 1;
-- 期待値: 100000 が既存日数分（新コードの日次実行後は 1000000 も増える）。

-- ===== 戻し方（10万円へ戻す場合・live は触らない） =====
-- 注意: trade_daily_pnl.payload->>'capital_jpy' は消さないこと。
-- 各日の元手が残っていれば、成績表が 100万円→10万円の差額 -90万円を損失と誤認しない。
--
-- begin;
-- with realized as (
--   select coalesce(sum(realized_pnl), 0)::numeric as realized_all
--     from public.trade_positions
--    where mode = 'paper'
--      and status = 'closed'
-- ),
-- prev_vals as (
--   select
--     100000::numeric as old_capital,
--     (100000::numeric + realized_all) as old_equity,
--     greatest(100000::numeric, 100000::numeric + realized_all) as old_peak
--   from realized
-- )
-- update public.trade_risk_state r
--    set capital_jpy = p.old_capital,
--        peak_equity = p.old_peak,
--        current_equity = p.old_equity,
--        drawdown_pct = case
--          when p.old_peak > 0 then greatest(0, (p.old_peak - p.old_equity) / p.old_peak)
--          else 0
--        end,
--        updated_at = now()
--   from prev_vals p
--  where r.id = 'paper';
-- commit;
