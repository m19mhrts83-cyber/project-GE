-- 58_ 自律化 段階4: ホーク（Grok 参謀）へ回したイベントの記録列
-- 決定2「(A) 既存テーブルに列を足す」・決定3「ホークへは担当未定・要判断だけ」。共通テーブルは新設しない。
-- 追加のみ・既定値なし（null＝回していない）。既存の読み手（processed_at・status）はそのまま動く。
-- この列が無いあいだ、317 の段階4は「読めない＝回さない」で止まっている（ラベルは付かない）。
-- 正本: docs/AIエージェントチーム/58_自律化_4合図共通仕様とTodoistイベント検知_草案_20261112.md

-- routed_to: 回した先（'hawk'＝タスクにラベル「要ホーク」を付けた／'hawk:failed'＝付けられなかった。取り直さない）
alter table public.todoist_webhook_events
  add column if not exists routed_to text;

alter table public.todoist_webhook_events
  add column if not exists routed_at timestamptz;

-- 「同じタスクは一度だけ」の確認に使う（回した行だけの小さな索引）
create index if not exists todoist_webhook_events_routed_item_idx
  on public.todoist_webhook_events ((event_data ->> 'item_id'))
  where routed_to is not null;
