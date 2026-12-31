-- AI 動画の注釈（字幕を保存しない要約の根拠・時刻・検証状態・見直し日）。題・URL・要約は既存の yt_videos。
-- 表を1つ足すだけ。既存の表・行・関数・権限には触れない。戻し方は ../rollback/20261231_yt_ai_notes.sql。
-- 見せる範囲は yt_videos と同じ: RLS 有効・policy なし・service_role だけ。delete は渡さない。
-- 正本は Mac の SQLite、ここは写し（scripts/yt_knowledge.py push）。字幕の本文と概要欄の原文は入れない。

create table if not exists public.yt_ai_notes (
  video_id text primary key references public.yt_videos(video_id),
  domain text not null,
  kind text not null check (kind in ('news','knowhow')),
  -- 要約の根拠。字幕なしの要約を「字幕あり」と区別する
  summary_basis text not null check (summary_basis in ('captions','captions_transient','description_chapters','title_description')),
  channel_id text,
  evidence jsonb not null default '[]'::jsonb,  -- [{claim, start_sec, basis, evidence_url}]。時刻が分からない時は start_sec が null
  products jsonb not null default '[]'::jsonb,
  steps jsonb not null default '[]'::jsonb,
  verification text not null check (verification in ('unverified','trial','adopted','obsolete')),
  verification_note text,
  review_on date not null,
  rights jsonb not null,
  collected_at timestamptz,
  saved_at timestamptz not null,
  row_hash text not null,
  -- 内容を確かめていない要約に、手順を書かない
  check (summary_basis in ('captions','captions_transient') or steps = '[]'::jsonb)
);

comment on table public.yt_ai_notes is 'YouTube knowledge box: notes on AI videos (basis, timed evidence, verification, review date). Owner-only, service_role only.';

alter table public.yt_ai_notes enable row level security;
revoke all on public.yt_ai_notes from public, anon, authenticated, service_role;
grant select, insert, update on public.yt_ai_notes to service_role;
