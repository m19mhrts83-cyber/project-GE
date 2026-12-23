-- KPI ボードのボタンの取り消し（直し v2 の 3段目・アイテム592・2026-12-24 アルテイシアの点検）
-- jarvis-dashboard PJ ／ 20261223_kpi_board_actions.sql の後に当てる。何度当てても同じ結果になる。
--
-- 形:
-- - op_id: 画面が1押しごとに作る操作 ID（UUID）。同じ ID の送り直しは1行のまま（一意）。
-- - 取り消しは行を消さず、action='undo'・undo_of=<元の操作 ID> の行を足す。同じ押下の取り消しは1行だけ（一意）。
-- - 「担当に渡す」を取り消した行は handoff_state='cancelled'（拾い役は pending だけを見るので拾わない）。
-- 行は消さない。権限は変えない（service_role の select・insert・update だけ）。

alter table public.kpi_board_actions
  add column if not exists op_id text,
  add column if not exists undo_of text;

alter table public.kpi_board_actions drop constraint if exists kpi_board_actions_op_id_check;
alter table public.kpi_board_actions add constraint kpi_board_actions_op_id_check
  check (op_id is null or op_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$');
alter table public.kpi_board_actions drop constraint if exists kpi_board_actions_undo_of_check;
alter table public.kpi_board_actions add constraint kpi_board_actions_undo_of_check
  check (undo_of is null or undo_of ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$');

alter table public.kpi_board_actions drop constraint if exists kpi_board_actions_action_check;
alter table public.kpi_board_actions add constraint kpi_board_actions_action_check
  check (action in ('done', 'later', 'handoff', 'undo'));

-- 打ち消す行は必ず元の操作 ID を指し、ほかの行は指さない
alter table public.kpi_board_actions drop constraint if exists kpi_board_actions_undo_shape_check;
alter table public.kpi_board_actions add constraint kpi_board_actions_undo_shape_check
  check ((action = 'undo') = (undo_of is not null));

alter table public.kpi_board_actions drop constraint if exists kpi_board_actions_handoff_state_check;
alter table public.kpi_board_actions add constraint kpi_board_actions_handoff_state_check
  check (handoff_state is null or handoff_state in ('pending', 'sent', 'failed', 'cancelled'));

create unique index if not exists kpi_board_actions_op_id_key on public.kpi_board_actions (op_id) where op_id is not null;
create unique index if not exists kpi_board_actions_undo_of_key on public.kpi_board_actions (undo_of) where undo_of is not null;
create index if not exists kpi_board_actions_row_created_idx on public.kpi_board_actions (row_id, created_at desc);

comment on column public.kpi_board_actions.op_id is 'Operation id (UUID) made by the screen per press. Resending the same id keeps one row.';
comment on column public.kpi_board_actions.undo_of is 'For action=undo: the op_id of the press this row cancels. The original row is kept.';
