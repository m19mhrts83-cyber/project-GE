-- 音声入力の読み替え辞書: 実在の語の目印（2026-12-08 松野さん決定）
-- Zapier・Dify のような実在の道具名は、confirmed でも自動で置き換えず、印〔→候補?〕だけ付ける。
-- status は変えない。目印を付ける行は運用で決める（中身は公開リポに書かない）。

alter table public.voice_corrections add column if not exists real_word boolean not null default false;
comment on column public.voice_corrections.real_word is
  'Real tool/product name (e.g. Zapier, Dify). apply never auto-replaces it, even when confirmed; it only marks. Decided by owner 2026-12-08.';
