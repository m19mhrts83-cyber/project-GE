-- 先に非公開側の公庫の2ビューを外す SQL を当てる。その後にこれを当てると、
-- 賃貸の4ビュー（アイテム673）が外れ、読み口を 20270101_jugemu_read.sql の13ビューに戻す。元の表と鍵は触らない
begin;
create or replace view jugemu_private.catalog as
  select * from (values
    ('schedule_heartbeats', 'day', '定時の動き（1日1仕事1行）'),
    ('red_signals', null, '続く赤の今の状態'),
    ('red_signal_stage', null, '続く赤の段階と次に見る日'),
    ('integrity_checks', 'check_date', '記録の健康の点検'),
    ('kpi_weekly_counts', 'week_start', '週の KPI の数。unmeasured は未計測で0ではない'),
    ('ai_token_usage', 'day', 'AI の使用量（日・モデル・ボットごとの合計）'),
    ('agent_handoffs', '(happened_at at time zone ''Asia/Tokyo'')::date', '4者の交代と在不在'),
    ('property_research_runs', 'run_date', '物件調査の回（3者共通）の件数と結果'),
    ('property_research_117_runs', 'run_date', '物件調査の代行（117）の回の件数と結果'),
    ('deal_stall_113_runs', 'day', '止まった案件の見張り（113）の件数'),
    ('owner_decision_counts', 'day', '松野さんの判断の件数（場所と種類ごと）'),
    ('watch_status_ops', null, '運用の見張りの今の状態'),
    ('mac_watch_status', null, 'Mac の見張りの今の状態')
  ) c(name, day_expr, description);
drop view if exists jugemu_private.v_rental_txn_rows, jugemu_private.v_rental_bs_check, jugemu_private.v_rental_txn_monthly, jugemu_private.v_rental_mq_monthly;
commit;
