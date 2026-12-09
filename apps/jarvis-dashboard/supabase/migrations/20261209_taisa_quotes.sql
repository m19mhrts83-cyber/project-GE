-- 大佐語録（2026-12-09・アイテム382）: 大佐（Orca ボット ★000特命_シャア大佐）が返事に添えた
--   ① シャア・ガンダムの名台詞のもじり（mojiri） ② 最後の1行の格言（kakugen）を週1で貯める。
-- jarvis-dashboard PJ（owner_decisions・voice_corrections と同じ本番 DB）。画面は /taisa-goroku。
--
-- 1行 = 言葉1つ。同じ言葉は重ねない（quote_key = 記号・絵文字・空白を除いた本文の sha1 先頭16桁）。
-- 書く: scripts/jarvis_taisa_goroku.py（Mac・土曜の朝 launchd・AI を呼ばない）。読む: ダッシュボードのサーバー側。どちらも service_role。
-- 本文は公開リポに置かない。scene（場面の一言）はスクリプトの決まった言葉の表から選ぶだけ（取引先名・物件名・金額・人名を入れない）。
-- anon / authenticated には何も付けない。

create table if not exists public.taisa_quotes (
  id bigserial primary key,
  quote_key text not null unique check (length(quote_key) between 8 and 64),
  kind text not null check (kind in ('mojiri', 'kakugen')),
  body text not null check (length(body) between 1 and 300),
  source_label text check (source_label is null or length(source_label) <= 120),  -- 格言の出典／もじりの元の台詞
  scene text check (scene is null or length(scene) <= 20),
  said_on date not null,               -- 最初に言った日（JST）
  said_at timestamptz,
  ref text check (ref is null or length(ref) <= 160),  -- どの会話か（Claude Code の記録の session id#uuid。本文は入れない）
  created_at timestamptz not null default now()
);

create index if not exists taisa_quotes_said_on_idx on public.taisa_quotes (said_on desc, kind);

alter table public.taisa_quotes enable row level security;
revoke all on table public.taisa_quotes from anon, authenticated;
grant select, insert, update on table public.taisa_quotes to service_role;
grant usage, select on sequence public.taisa_quotes_id_seq to service_role;

comment on table public.taisa_quotes is
  'Colonel (Orca bot 000) quotes: Gundam line parodies (mojiri) and closing maxims (kakugen), collected weekly from local chat logs without AI. One row per distinct phrase. service_role only.';
