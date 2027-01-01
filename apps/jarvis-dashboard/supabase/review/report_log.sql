-- 【案・未適用】報告ログの表（ミッション011・アイテム855・2027-01-01 松野さん決定①「正本は最初から Supabase の表」）
-- 本番へ当てるのは別の承認。supabase/review/ に置き、migrations/ には入れない。
-- 前提: 20261129_app_members_a_table.sql（private.app_is_owner / app_is_member）。
-- 足すだけ: 新しい表1つ・関数1つ・トリガー1つ・規則2つ・挿入専用ロール1つ。既存の表・関数・許可値は変えない。
-- 戻し方: drop table public.report_log; drop function public.report_log_stamp();
--         revoke usage on schema public from report_log_writer; drop role report_log_writer;
--
-- 1行 = 1回の記録（見込み／見込みの更新／実績／止め／失敗）。上書きと削除はできない（履歴がそのまま残る）。
-- 値が無い欄は null = 未計測（0 を入れて埋めない）。差（分・%）は持たず、読む時に計算する。
-- 松野さん本人の実働と先方への請求の欄は作らない（A7）。監査の判定の結果はこの表に書かない（A8）。

create table public.report_log (
  id bigint generated always as identity primary key,
  recorded_at timestamptz not null default now(),   -- DB の時刻（トリガーで上書き）
  recorded_by uuid,                                 -- 書き手の鍵の利用者 ID（持たない鍵は null）
  kind text not null check (kind in ('estimate', 'estimate_update', 'result', 'stopped', 'failed')),
  -- A1 共通ID
  item integer not null check (item > 0),
  run_kind text not null check (run_kind in ('dispatch', 'automation_run', 'thread_ts', 'bot_handoff', 'self')),
  run_id text not null check (run_id ~ '^[A-Za-z0-9_.:-]{1,100}$'),
  -- 依頼を見分ける値は item ＋ request_ts（最初の依頼の時刻。UNIX 秒.6桁＝Slack の ts の形だけ。集計の request_key と同じ）。
  -- やり直し（別の run_id）でも最初の依頼の値を引き継ぐ。別の書き方を通すと同じ依頼が2つに割れるので形を固定する
  request_ts text not null check (request_ts ~ '^[0-9]{10}\.[0-9]{6}$'),
  -- A2 見込み（分の幅は low〜high）
  work_type text not null check (work_type in ('調査', '資料作成', '資料の直し', 'コード', '画面操作', '定型')),
  est_minutes_low numeric check (est_minutes_low >= 0),
  est_minutes_high numeric check (est_minutes_high >= est_minutes_low),
  est_due timestamptz,
  -- A3 自動で取る物
  agent text not null check (char_length(agent) between 1 and 60),
  model text check (char_length(model) <= 80),
  model_switched boolean,
  started_at timestamptz,
  -- A4 完了は2列
  internal_done_at timestamptz,
  shown_at timestamptz,
  -- A5 内訳（秒）
  processing_secs integer check (processing_secs >= 0),
  wait_owner_secs integer check (wait_owner_secs >= 0),       -- 本人の確認待ち
  wait_external_secs integer check (wait_external_secs >= 0),
  rework_secs integer check (rework_secs >= 0),
  cause text check (cause in ('none', 'wait', 'dependency', 'retry', 'model_switch', 'scope_change', 'estimate_basis', 'capacity', 'other', 'no_estimate')),
  reason text check (char_length(reason) <= 200),   -- 差の理由だけ。本文・個人名・金額は書かない
  constraint report_log_estimate_has_value check (kind not in ('estimate', 'estimate_update') or est_minutes_low is not null or est_due is not null)
);

-- 当初の見込みは依頼ごとに1行だけ（固定）。run_id が変わっても2件目は入らない。直す時・やり直しの時は estimate_update を足す
create unique index report_log_initial_estimate on public.report_log (item, request_ts) where kind = 'estimate';
create index report_log_item on public.report_log (item, recorded_at);

-- security definer: 挿入専用ロールは auth スキーマを使えないため
create function public.report_log_stamp() returns trigger language plpgsql security definer set search_path = '' as $$
begin
  new.recorded_at := now();
  new.recorded_by := auth.uid();
  return new;
end;
$$;
revoke all on function public.report_log_stamp() from public, anon, authenticated, service_role;
create trigger report_log_stamp before insert on public.report_log for each row execute function public.report_log_stamp();

-- 書く権限と読む権限を分ける
--   書く: report_log_writer だけ（挿入のみ。読めず、直せず、消せない）
--   読む: 本人の役だけ（KPI の画面も本人のログインで読む）
--   service_role（Mac の定時が持つ管理鍵）は RLS を越えるので、表の権限そのものを与えない
create role report_log_writer nologin;
grant usage on schema public to report_log_writer;
alter table public.report_log enable row level security;
revoke all on table public.report_log from public, anon, authenticated, service_role;
grant insert on table public.report_log to report_log_writer;
grant select on table public.report_log to authenticated;
create policy report_log_writer_insert on public.report_log for insert to report_log_writer with check (true);
create policy report_log_owner_select on public.report_log for select to authenticated using ((select private.app_is_owner()));
-- 適用の承認の時に別に決める（ここでは当てない）: API から使うなら grant report_log_writer to authenticator; と、
-- role=report_log_writer の鍵の発行・置き場所。書き手の実行環境には管理鍵を置かない。挿入は return=minimal（読み返せない）
