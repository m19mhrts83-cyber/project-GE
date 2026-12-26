---
name: todoist-batch-sweep
description: >-
  Todoist残タスクを並列バッチで掃除し、確認のみはJarvisが完了、要判断だけオーナーに残す。
  Use when the user asks for Todoist掃除、並列モード、簡単タスク順次、オーナー確認の負荷削減、
  「確認だけで消せる」、または /todoist-batch（入口俯瞰は /todoist）。
---

# Todoist 掃除・並列バッチ

## 目的

タスク数が多いとき、**松野の判断リソースをクリティカルだけに集中**する。  
実行は並列可。確認はまとめる。**確認だけで閉じられるもの**は Jarvis が `complete-task` まで進めてよい。

## 依頼テンプレ（ユーザー）

```
【Todoist掃除・並列モード】
対象: apps / ai_raimo の quick・表確認・要Jarvis連携
件数: 最大5
やり方: 別処理で並列可。対外送信・振込・解約は除外
止め位置: オーナー確認まで（ただし確認のみはJarvis完了可）
報告: 最後に一覧1ブロックだけ
```

## 分類（処置後）

| ラベル | 意味 | 完了権限 |
|---|---|---|
| **確認のみ** | 事実確認・画面照合・状態resume・既定どおりの確認結果。方針選択なし | **Jarvis が close 可**（オーナー確認列を経由してすぐ `complete-task`） |
| **要オーナー判断** | 方針・金額・対外・解約・HOLD・検討・曖昧・自信なし | オーナー確認に残す。チャットで短く聞く |
| **除外** | 対外送信・振込・解約・課金変更 | バッチに入れない |

### 確認のみの例

- `[表確認]` / UI確認で「一致／不一致」1行が出せた
- 画面に件数があるか等の yes/no 確認だけ
- launchd resume 等、観測可能な復旧で宿題が消える
- 既に正本 state で完了済みと分かるフォローのクローズ（再生成リスクをコメントに明記）

### 要オーナー判断の例

- 「検討する」「どうする？」
- 資金移動・返済・カード退会・年額切替
- 対外メール／LINE 送信
- 実装方針が複数ある／失敗リスクが高い

## コメント（必須・省略不可）

バッチでも単件でも、やったことは **Todoist コメント**に残す（チャット／Slack は要約）。  
形式は `jarvis-todoist-owner-confirm.mdc` と同型（サマリ＋アウトプット）。コメント無しの close 禁止。
**1行目先頭に `【Jarvis】` を必ず付ける**（FRIDAY は `【FRIDAY】`・ホークは `【ホーク】`／共通トークンのため編集ツール識別用）。

## 手順

1. 対象ラベル／レーンから最大 N 件を選ぶ（簡単・Jarvis可優先）
2. 並列可ならレーンを分けて処置（対外・金は触らない）
3. 各タスクにコメント（サマリ＋アウトプットリンク）— **必須**
4. **確認のみ** → `オーナー確認` 経由で即 `complete-task`（定型コメント必須）
5. **要判断** → `オーナー確認` に残し、聞きたいことをコメント＋報告ブロック
6. チャット報告は **最後に1ブロック**（途中の都度確認はしない）

### complete-task コメント（確認のみ）

```
【Jarvis】タスク完了したよ（確認のみクローズ）
サマリ: …
アウトプット:
- […](https://…)
```

### 報告フォーマット

```
📎 Todoist掃除バッチ（YYYY-MM-DD）
【Jarvis完了・確認のみ】
- [lane] タイトル — id=… — 1行結果
【オーナー判断待ち】
- [lane] タイトル — id=… — 聞きたいこと1行
【次】
- 続けてバッチする／止める
```

## 共有正本

- Cursor コマンド: `.cursor/commands/todoist-batch.md`／入口 `.cursor/commands/todoist.md`
- Cursor ルール: `.cursor/rules/jarvis-todoist-batch-sweep.mdc`／`jarvis-chat-open-complete-313.mdc`
- 完了二段・コメント必須: `.cursor/rules/jarvis-todoist-owner-confirm.mdc`
- 社員 313: `docs/AIエージェントチーム/300_品質・タスク運用管理室/313_完了候補確認係/`（`flow.md`・`PROGRESS.md`）
- CLI: `scripts/jarvis_todoist_313_digest.py`（L1→#consult→了承後close）
- 社員 312（起票）: `docs/AIエージェントチーム/300_品質・タスク運用管理室/312_Todoist起票整理係/CLAUDE.md`

## 人に渡す時に変える所

- `config/personal.example.env` を見て、本人の `SLACK_OWNER_USER_ID`、3つの `SLACK_CHANNEL_*`、`SLACK_WORKSPACE_DOMAIN`、`GMAIL_ADMIN_EMAIL`・`GMAIL_ESTATE_EMAIL` を相手の値にする。本物は非公開 `.env.jarvis_private` に置く。
- 312 collect は環境変数を優先し、空・未設定なら作業リポまたはホーム配下 `git-repos` の非公開 env を読む。別の場所は `JARVIS_ENV_FILE` で指定する。GHA は同名のリポジトリ Secrets に登録する。
- `config/todoist_projects.yaml` のレーン・プロジェクト、対象ラベル、コメントの名乗りと完了承認者を相手の運用に合わせる。313 の「確認のみ」の範囲と了承の境界を先に確認する。
- 定時の見張りを使う場合は `SCHEDULE_WATCH_LAUNCHD_PREFIX` を相手の launchd ラベルに合わせる。末尾の区切りも含める（`SCHEDULE_WATCH_FAMILY_JOB_PREFIX` は 2026-12-22 から使わない）。
- 文面・判定に残る本人の名前は引き渡し前に確認する（今週の変更では名前の直書きは対象外）。

## 入れる物の一覧

- Python 3.11 以上と、このリポの `scripts/`・`config/`。定時の見張りには PyYAML が必要。
- Todoist の接続（`TODOIST_API_TOKEN`）、Slack Bot と投稿先 Webhook、Supabase の `JARVIS_SUPABASE_URL`・`JARVIS_SUPABASE_SERVICE_ROLE_KEY`。秘密は非公開 env または GHA Secrets に置く。
- 312 の起票候補と313 の完了候補を扱う Nody（`apps/loopware`）と、既存のテーブル・判断ログ。リンク署名には `LOOPWARE_ACCESS_KEY` を設定する。
- 定時を使う場合は `.github/workflows/todoist-312-collect.yml` と既存313の定時を確認する。Mac の定時監視は `launchd/schedule_watch_runner.sh` を使う。スキルを渡すだけでは定時を有効にしない。

## やらないこと

- 要判断を黙って close
- 対外送信・金・削除をバッチに混ぜる
- 1件ごとにチャットで「いいですか？」を聞く（バッチ報告にまとめる）
