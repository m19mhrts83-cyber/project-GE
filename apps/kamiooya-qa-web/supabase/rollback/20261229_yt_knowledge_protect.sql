-- 20261229_yt_knowledge_protect.sql を戻す。行も既存の列の値も消さない（足した列 owner_sources だけ落とす）。
drop trigger if exists yt_videos_protect on public.yt_videos;
drop trigger if exists yt_captions_protect on public.yt_captions;
drop function if exists public.yt_videos_protect();
drop function if exists public.yt_captions_protect();
alter table public.yt_videos drop column if exists owner_sources;
