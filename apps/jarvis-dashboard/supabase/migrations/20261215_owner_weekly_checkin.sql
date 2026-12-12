-- 週1の1問の置き場（owner_weekly_checkin）— 2026-12-12 松野さん了承・アイテム458 C
-- 足すだけ（既存の表は触らない）。1行 = 1週（week_start は月曜・日本時間）。
-- 値は大佐が土曜の見直しで書く（scripts/jarvis_owner_checkin.py checkin）。画面は KPI タブの「週1の1問」。
--   alloc      : 領域別の時間配分（時間）。キーは space（宇宙）/ realestate（不動産）/ ai_team（AIチーム）/ ai_consult（AIコンサル）/ family_health（家族・健康）
--   space_step : 宇宙に一歩進んだか（true/false。聞けなかった週は null）
--   note       : ひと言（短く）
-- service_role だけが読み書きする（画面はサーバー側で読む）。

create table if not exists public.owner_weekly_checkin (
  week_start date primary key,
  alloc jsonb not null default '{}'::jsonb,
  space_step boolean,
  note text check (note is null or length(note) <= 400),
  recorded_by text not null default 'taisa',
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

alter table public.owner_weekly_checkin enable row level security;
