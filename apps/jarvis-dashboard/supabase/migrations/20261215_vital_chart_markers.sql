-- Quiet Edge: グラフの「治療日マーカー」日付リスト。
-- 日付そのものは公開リポに置かず、この表（非公開 DB）へ 1 行ずつ足す。
-- 追加例: insert into public.vital_chart_markers (marked_on) values ('YYYY-MM-DD');
create table if not exists public.vital_chart_markers (
  marked_on date primary key,
  kind text not null default 'treatment',
  created_at timestamptz not null default now()
);

alter table public.vital_chart_markers enable row level security;

drop policy if exists vital_chart_markers_auth_all on public.vital_chart_markers;
create policy vital_chart_markers_auth_all on public.vital_chart_markers
  for all to authenticated
  using ((select private.app_is_owner()))
  with check ((select private.app_is_owner()));

grant select, insert, update, delete on public.vital_chart_markers to authenticated, service_role;
