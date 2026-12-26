-- KPI ボードの「担当に渡す」の結果を行に書き戻す（4者協議の締めの分 C1・アイテム592・2026-12-24）
-- jarvis-dashboard PJ ／ 20261224_kpi_board_actions_undo.sql の後に当てる。何度当てても同じ結果になる。
-- 【案】本番へ当てるのは大佐（点検の後）。当てる前でも画面と拾い役は動く（その間は「担当に渡し済み（時刻）」とだけ出る）。
--
-- 形:
-- - handoff_to: 渡した先の呼び名（担当のボットの名前。例 ラス隊長）。取引先名・人の名前は入れない。
-- - handoff_item: 大佐が作った Orca のアイテムの番号。画面はこの番号で行とアイテムをつなぐ。
-- 書くのは拾い役（scripts/jarvis_kpi_board_handoff.py mark --sent --item <N> --to <担当>）だけ。
-- 行は消さない。権限は変えない（service_role の select・insert・update だけ）。

alter table public.kpi_board_actions
  add column if not exists handoff_to text,
  add column if not exists handoff_item integer;

alter table public.kpi_board_actions drop constraint if exists kpi_board_actions_handoff_to_check;
alter table public.kpi_board_actions add constraint kpi_board_actions_handoff_to_check
  check (handoff_to is null or length(handoff_to) between 1 and 40);
alter table public.kpi_board_actions drop constraint if exists kpi_board_actions_handoff_item_check;
alter table public.kpi_board_actions add constraint kpi_board_actions_handoff_item_check
  check (handoff_item is null or handoff_item > 0);

-- 結果を持てるのは「担当に渡す」の行だけ
alter table public.kpi_board_actions drop constraint if exists kpi_board_actions_handoff_result_shape_check;
alter table public.kpi_board_actions add constraint kpi_board_actions_handoff_result_shape_check
  check (action = 'handoff' or (handoff_to is null and handoff_item is null));

create index if not exists kpi_board_actions_handoff_item_idx on public.kpi_board_actions (handoff_item) where handoff_item is not null;

comment on column public.kpi_board_actions.handoff_to is 'For action=handoff: who the item was assigned to (bot name only; no partner or personal names).';
comment on column public.kpi_board_actions.handoff_item is 'For action=handoff: the Orca item number created from this row.';
