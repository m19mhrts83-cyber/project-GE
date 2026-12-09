-- 音声入力の読み替え辞書（Typeless・Speakly の誤記 → 正しい語）（2026-12-08・松野さん決定: 置き場所は Supabase の表）
-- jarvis-dashboard PJ（owner_decisions・agent_handoffs と同じ本番 DB。全ボットが既に JARVIS_SUPABASE_* で読める）
--
-- 1行 = 「この誤記は、この語の聞き違い」1件。
--   status: proposed（会話からの推定。apply では印だけ）/ confirmed（松野さんが明言・確認済み。apply で置き換え）/ rejected（違った）
-- 中身（人名・社名・物件名）は公開リポに入れない。リポにあるのはこの定義と scripts/voice_fix.py だけ。
-- 書く・読む: scripts/voice_fix.py（Mac・ボット）、ダッシュボードのサーバー側。どちらも service_role。
-- anon / authenticated には何も付けない。行は消さない（違ったら rejected にする）。

create table if not exists public.voice_corrections (
  id bigserial primary key,
  wrong_text text not null check (length(wrong_text) between 1 and 100),
  correct_text text not null check (length(correct_text) between 1 and 100),
  kind text not null default 'general' check (kind in ('person', 'company', 'property', 'tool', 'general')),
  source text,                       -- どこで見つけたか（MEMORY のファイル名・会話の session id など。本文は入れない）
  first_seen date,
  hits integer not null default 0,   -- apply で当たった回数（目安）
  status text not null default 'proposed' check (status in ('proposed', 'confirmed', 'rejected')),
  confirmed_by text,                 -- matsuno / memory（MEMORY に松野さんの明言として残っていた）など
  confirmed_at timestamptz,
  note text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (wrong_text, correct_text)
);

create index if not exists voice_corrections_status_idx on public.voice_corrections (status, kind);

alter table public.voice_corrections enable row level security;
revoke all on table public.voice_corrections from anon, authenticated;
grant select, insert, update on table public.voice_corrections to service_role;
grant usage, select on sequence public.voice_corrections_id_seq to service_role;

comment on table public.voice_corrections is
  'Voice-input (Typeless/Speakly) misrecognition dictionary: wrong_text -> correct_text. confirmed rows are auto-replaced, proposed rows are only marked. service_role only; rows are never deleted (use rejected).';
