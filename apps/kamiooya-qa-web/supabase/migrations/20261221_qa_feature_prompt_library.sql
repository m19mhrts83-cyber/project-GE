-- スイッチ prompt_library: AIナビに「プロンプト集」タブ（並べた文面とコピーボタンだけ。ナビ側で AI を呼ばない）。2026-12-21。
-- 12/21 松野さん「運営さんに相談する前に一度具体化して、私だけが見られるような形に」→ まず松野さんだけ（answer_feedback と同じ owner）。
-- reviewers・管理者全員・会員全員には広げない（1月の運営協議の後に別の了承で stage を変える）。
-- 中身はテーブルではなく lib/promptLibraryData.ts（差し替えは raimo-auth の deploy だけ）。
insert into public.qa_feature_flags(feature, stage, owner_ids, reviewer_ids, note)
select 'prompt_library', 'owner', owner_ids, '{}'::text[],
  'プロンプト集タブ（エリア調査・周辺MAP・募集の文面。文面を並べてコピーするだけ）'
from public.qa_feature_flags where feature = 'answer_feedback'
on conflict (feature) do nothing;
