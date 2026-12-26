-- Preparation only. Apply after explicit production approval (松野さんの一言の後)。
-- スイッチ long_chat_light を reviewers（松野さん＋運営の確認者1人）から all（会員全員）へ。
-- 2026-12-26 00:45 運営の確認者「問題ございません」、12/26 松野さん「全員に出してよい」。
-- 戻すとき: update public.qa_feature_flags set stage='reviewers', updated_at=now() where feature='long_chat_light';
update public.qa_feature_flags
set stage = 'all', updated_at = now()
where feature = 'long_chat_light' and stage in ('owner', 'reviewers', 'admins');
