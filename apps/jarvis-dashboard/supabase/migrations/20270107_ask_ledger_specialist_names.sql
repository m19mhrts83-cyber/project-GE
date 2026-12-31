-- 質問台帳: スペシャリスト6体の名前を足す（アイテム642・ミッション009・2026-12-31 大佐決定）
-- 先に 20261227_ask_ledger.sql を当てる。何度当てても同じ結果になる。
-- 20261227_ask_ledger.sql を当て直すと、名前の決まりが前に戻る（6体の書き込みは断られる側に倒れる）。その時はこれも当て直す。
--
-- 変えるのは名前の決まり ask_private.agent_ok の1つだけ。前から通る名前は全部そのまま通る。
--   足す名前: specialist_001 〜 specialist_006（001 ジョナサン・002 ジョセフ・003 ディオ・004 ワムウ・005 ブチャラティ・006 スピードワゴン）
-- 変えない物: 表・行・ほかの関数・権限・直接の口の鍵（direct_tokens に登録できるのは番頭・ジュゲム・ミス・レモンだけのまま）。
-- 名前は今までどおり CLI の自己申告。これで本人専用の口ができるわけではない。
--
-- 戻し方: 6体の名前の行が無い時だけ、20261227_ask_ledger.sql の agent_ok の定義を当て直す。
--   行がある間に戻すと、その行の更新が表の制約で止まる。

create or replace function ask_private.agent_ok(p text)
returns boolean language sql immutable set search_path = ''
as $$ select coalesce(p ~ '^(taisa|banto|hawk|jugemu|miss_lemon|captain_[0-9]{3}|specialist_00[1-6])$', false) $$;

revoke all on function ask_private.agent_ok(text) from public, anon, authenticated;
