-- 動画の要約ストック（YouTube の字幕と要約）。正本は Mac の SQLite、ここは写し。
-- 見せる範囲は松野さんだけ: RLS 有効・policy なし・service_role だけに GRANT。
-- 書き込みは scripts/yt_knowledge.py push（video_id で上書き）。delete は渡さない。
-- AI ナビには紐付けない: knowledge_sources / knowledge_chunks には入れず、埋め込みも作らない。
-- 入れる先はチャンネルごと（手元の sources.yaml の store）。個人用（jarvis-dashboard）に置くチャンネルが出たら、
-- 同じこのファイルをそちらにも当てる（プロジェクト固有の物に触れない）。

create extension if not exists pgroonga with schema extensions;

create table public.yt_videos (
  video_id text primary key check (video_id ~ '^[A-Za-z0-9_-]{11}$'),
  sources text[] not null default '{}',
  title text,
  url text not null,
  channel_name text,
  published_date date,
  duration_sec numeric,
  members_only boolean,
  caption_status text not null check (caption_status in ('pending','available','none','error')),
  caption_kind text,
  caption_language text,
  summary text,
  tags text[] not null default '{}',
  key_numbers jsonb not null default '[]'::jsonb,
  summary_model text,
  summary_saved_at timestamptz,
  ai_navi boolean not null default false,  -- AI ナビに紐付けてよいか（印だけ。今これを読む処理は無い）
  row_hash text not null,
  updated_at timestamptz not null default now()
);

create table public.yt_captions (
  video_id text primary key references public.yt_videos(video_id),
  body text not null,
  char_count integer not null,
  content_hash text not null,
  updated_at timestamptz not null default now(),
  -- 途中で欠けた本文を入れない
  check (char_count = char_length(body)),
  check (content_hash = md5(body))
);

comment on table public.yt_videos is 'YouTube knowledge box: video metadata and AI summaries. Copy of a local SQLite DB; owner-only, service_role only.';
comment on table public.yt_captions is 'YouTube knowledge box: plain-text captions, one row per video. Owner-only, service_role only.';

create index yt_videos_text_pgroonga on public.yt_videos using pgroonga (title, summary);
-- 自動字幕は語の途中で改行するので、改行を除いた形で索引を張る
create index yt_captions_body_pgroonga on public.yt_captions using pgroonga ((replace(body, E'\n', '')));

create function public.yt_touch_updated_at() returns trigger
language plpgsql set search_path = '' as $$
begin
  new.updated_at := now();
  return new;
end $$;
create trigger yt_videos_touch before update on public.yt_videos
  for each row execute function public.yt_touch_updated_at();
create trigger yt_captions_touch before update on public.yt_captions
  for each row execute function public.yt_touch_updated_at();

alter table public.yt_videos enable row level security;
alter table public.yt_captions enable row level security;
revoke all on public.yt_videos, public.yt_captions from public, anon, authenticated, service_role;
grant select, insert, update on public.yt_videos, public.yt_captions to service_role;

-- 検索。語を空白で区切ると AND、OR と書くと OR。題名・要約・字幕のどれか1つの欄で条件を満たした動画を返す。
create function public.yt_search(p_query text, p_source text default null, p_limit integer default 20)
returns table (video_id text, title text, url text, published_date date, sources text[],
               hit_in text[], summary text, caption_context text)
language sql stable set search_path = public, extensions as $$
  with hits as (
    select v.video_id, 'title' as field, 3 as weight from public.yt_videos v where v.title &@~ p_query
    union all
    select v.video_id, 'summary', 2 from public.yt_videos v where v.summary &@~ p_query
    union all
    select c.video_id, 'caption', 1 from public.yt_captions c where replace(c.body, E'\n', '') &@~ p_query
  ), ranked as (
    select h.video_id, array_agg(h.field order by h.weight desc) as hit_in, sum(h.weight) as score
    from hits h group by h.video_id
  ), picked as (
    select v.*, r.hit_in, r.score from ranked r join public.yt_videos v using (video_id)
    where p_source is null or p_source = any(v.sources)
    order by r.score desc, v.published_date desc nulls last, v.video_id
    limit greatest(1, least(coalesce(p_limit, 20), 100))
  )
  select p.video_id, p.title, p.url, p.published_date, p.sources, p.hit_in, p.summary,
         case when 'caption' = any(p.hit_in) then
           (pgroonga_snippet_html(replace(c.body, E'\n', ''), pgroonga_query_extract_keywords(p_query), 200))[1] end
  from picked p left join public.yt_captions c using (video_id)
  order by p.score desc, p.published_date desc nulls last, p.video_id;
$$;
revoke all on function public.yt_search(text, text, integer) from public, anon, authenticated;
grant execute on function public.yt_search(text, text, integer) to service_role;
revoke all on function public.yt_touch_updated_at() from public, anon, authenticated;
