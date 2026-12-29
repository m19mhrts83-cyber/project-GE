-- 動画の要約ストック: 別の手元（別の SQLite・別の書き手）から同じ動画を送っても、既存の中身が消えないようにする。
-- 行は消さない。列の追加1つ（owner_sources）とトリガー2つだけ。戻し方は ../rollback/20261229_yt_knowledge_protect.sql。
-- 持ち主 = 最初にその行を書いた側のチャンネル名（owner_sources）。
--   ・送ってきた sources が持ち主と重なる → 持ち主の更新。値は書き換えられる（空で消すことはできない）
--   ・重ならない → 別の書き手。空欄を埋めることと、sources を足すことだけ
-- 字幕の本文は、先に入ったものを残す（直す時はトリガー yt_captions_protect を一時的に止める）。

alter table public.yt_videos add column if not exists owner_sources text[];

create or replace function public.yt_videos_protect() returns trigger
language plpgsql set search_path = '' as $$
declare
  is_owner boolean;
begin
  new.owner_sources := coalesce(old.owner_sources, old.sources);
  is_owner := cardinality(new.owner_sources) = 0 or new.sources && new.owner_sources;
  new.sources := array(select distinct s from unnest(old.sources || new.sources) as s order by s);

  if is_owner then
    new.title := coalesce(new.title, old.title);
    new.channel_name := coalesce(new.channel_name, old.channel_name);
    new.duration_sec := coalesce(new.duration_sec, old.duration_sec);
    new.published_date := coalesce(new.published_date, old.published_date);
    new.members_only := coalesce(new.members_only, old.members_only);
    new.url := coalesce(new.url, old.url);
  else
    new.title := coalesce(old.title, new.title);
    new.channel_name := coalesce(old.channel_name, new.channel_name);
    new.duration_sec := coalesce(old.duration_sec, new.duration_sec);
    new.published_date := coalesce(old.published_date, new.published_date);
    new.members_only := coalesce(old.members_only, new.members_only);
    new.url := old.url;
    new.ai_navi := old.ai_navi;
    -- 持ち主の照合（push --verify）がずれないように、行のハッシュは持ち主のものを残す
    new.row_hash := old.row_hash;
  end if;

  -- 要約とその付き物はひとまとめ。新しい要約が空の時と、別の書き手が既存の要約に当てた時は、元を残す
  if old.summary is not null and (new.summary is null or not is_owner) then
    new.summary := old.summary;
    new.tags := old.tags;
    new.key_numbers := old.key_numbers;
    new.summary_model := old.summary_model;
    new.summary_saved_at := old.summary_saved_at;
  end if;

  -- 字幕が取れた行は、取れていない状態に戻さない
  if old.caption_status = 'available' and (new.caption_status <> 'available' or not is_owner) then
    new.caption_status := old.caption_status;
    new.caption_kind := old.caption_kind;
    new.caption_language := old.caption_language;
  end if;
  return new;
end $$;

drop trigger if exists yt_videos_protect on public.yt_videos;
create trigger yt_videos_protect before update on public.yt_videos
  for each row execute function public.yt_videos_protect();

create or replace function public.yt_captions_protect() returns trigger
language plpgsql set search_path = '' as $$
begin
  if old.body <> '' then
    new.body := old.body;
    new.char_count := old.char_count;
    new.content_hash := old.content_hash;
  end if;
  return new;
end $$;

drop trigger if exists yt_captions_protect on public.yt_captions;
create trigger yt_captions_protect before update on public.yt_captions
  for each row execute function public.yt_captions_protect();

revoke all on function public.yt_videos_protect() from public, anon, authenticated;
revoke all on function public.yt_captions_protect() from public, anon, authenticated;
