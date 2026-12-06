-- 社員ページのプロンプトの「原文の型」（2026-12-06）。
-- いけともさん（池田朋弘さん）のハンズオンで受講者に配られたプロンプトの型を置く。
-- 公開リポ（project-GE）には原文を入れないため、本文はこの表にだけ置く（元のファイルは非公開リポ
-- project-GE-private の config/iketomo_prompt_templates.private.json）。
-- ダッシュボードはログイン後にサーバー側（service_role）で読み、社員の値を差し込む。
-- 読めない時は公開の自作の文に戻る。anon / authenticated からは読めない。
create table if not exists public.agent_prompt_templates (
  key text primary key,
  version text not null,
  source text not null default '',
  body jsonb not null,
  active boolean not null default true,
  updated_at timestamptz not null default now()
);

alter table public.agent_prompt_templates enable row level security;
revoke all on public.agent_prompt_templates from anon, authenticated;
grant select, insert, update on public.agent_prompt_templates to service_role;

comment on table public.agent_prompt_templates is
  'Prompt templates from a paid workshop (attendee use only). Read server-side by service_role; never shipped in the public repo.';
