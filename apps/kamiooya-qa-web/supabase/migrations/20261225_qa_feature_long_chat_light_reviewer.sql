-- Preparation only. Apply after explicit production approval (松野さんの一言の後)。
-- スイッチ long_chat_light を owner（松野さんだけ）から reviewers（松野さん＋運営の確認者1人）へ（2026-12-25 松野さん指示）。
-- 確認者は Raimo の会員 id で指定する（メールは書かない）。全員（all）にはまだしない。
-- owner 以外の段階になっている時は何もしない（後から広げた設定を戻さない）。
update public.qa_feature_flags
set stage = 'reviewers',
    reviewer_ids = (select array_agg(distinct x) from unnest(reviewer_ids || array['16']::text[]) x),
    updated_at = now()
where feature = 'long_chat_light' and stage in ('owner', 'reviewers');
