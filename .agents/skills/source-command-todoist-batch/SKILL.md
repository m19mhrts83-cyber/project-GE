---
name: "source-command-todoist-batch"
description: "Migrated source command `todoist-batch`"
---

# source-command-todoist-batch

Use this skill when the user asks to run the migrated source command `todoist-batch`.

## Command Template

# /todoist-batch — Todoist 掃除・並列バッチ

**313 タスク処置係**＋ skill `todoist-batch-sweep` を起動する依頼コマンド。

## 既定テンプレ

```
【Todoist掃除・並列モード】
対象: apps / ai_raimo の quick・表確認・要Jarvis連携
件数: 最大5
やり方: 別処理で並列可。対外送信・振込・解約は除外
止め位置: オーナー確認まで（ただし確認のみはJarvis完了可）
報告: 最後に一覧1ブロックだけ
```

## 必須

- 各タスクに **コメント（サマリ＋アウトプット）**。確認のみ close は先頭 `【Jarvis】タスク完了したよ（確認のみクローズ）`
- コメント1行目先頭に **`【Jarvis】`** を必ず付ける（FRIDAY は `【FRIDAY】`）
- チャットは末尾1ブロックのみ（都度「いいですか？」しない）
- 正本: `.cursor/skills/todoist-batch-sweep/SKILL.md` · `313_完了候補確認係/CLAUDE.md`

入口俯瞰・起票は `/todoist`。

## 人に渡す時に変える所

- 対象のプロジェクト名（既定テンプレの `apps`・`ai_raimo`）… 相手の Todoist のプロジェクトに直す
- コメント先頭の名乗り（`【Jarvis】` など）… 相手の AI の呼び名に直す
- その他はスキル `todoist-batch-sweep` の同名の節と同じ

## 入れる物の一覧

- スキル `todoist-batch-sweep` の「入れる物の一覧」と同じ。このコマンドは呼び出しの型だけを持つ
