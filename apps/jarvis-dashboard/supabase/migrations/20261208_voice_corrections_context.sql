-- 音声入力の読み替え辞書: 実在の語（Zapier・Dify など）を本物の話の時に置き換えないための条件（2026-12-08）
-- status は変えない（confirmed / proposed の判断は松野さん）。置き換えの手前で外すだけ。
--   word_only   : 英数字の語の一部としては当てない（例: 「iCloud」の中の Cloud は当てない）
--   skip_if_near: 前後 near_chars 文字にこの語があれば当てない（大文字小文字を区別しない）
-- 加えて scripts/voice_fix.py は URL と `コード` の中を常に当てない。

alter table public.voice_corrections
  add column if not exists word_only boolean not null default false,
  add column if not exists skip_if_near text[] not null default '{}',
  add column if not exists near_chars integer not null default 20 check (near_chars between 1 and 200);
