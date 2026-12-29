# TASK — 714 議事録整理係

規格: [`30_共通Agentフォルダ規格_BCP`](../../30_共通Agentフォルダ規格_BCP_20261017.md)

| 項目 | 値 |
|---|---|
| task_id | task_dc976c4700e9 |
| agent_id | 714 |
| executor | codex |
| status | running |
| started_at | |
| finished_at | |

## 依頼

714のNotion保存成功後に構造化した本人TODO候補だけを312へ渡し、Slack個別了承後に起票する。2026-11-22本人承認。FlowForge実作図とモック検証を含む。

## 完了条件

- [ ] 期待する成果物が `output/`（または記した外部パス）にある
- [ ] `tests/` のチェックを通す
- [ ] 必要なとき Slack `#report`／`#consult`／`#ops` に報告

## 成果物

- 

## メモ・障害

- 

## 2026-11-22 実装結果

実装・検証とFlowForge改訂は完了。マージ・デプロイ・本番候補配送は未実施で別了承。入力契約・実行境界・復旧・過去6件の件数は714のdocs/saved-minutes-to-todo.mdを参照。旧ローカル下書きの削除は未承認のため実施していない。

## 本人判定の改訂（2026-11-22）

初回18件の保留理由を分類し、本人表記を非公開設定へ移す。未知表記は推測しない。確認待ちの対応は有効にせず、枠・判定・合成データテストを先行する。#555は最新mainへrebase済み、登録とツールのマージ済み内容を保持。

## 2026-12-30 試運転版（アイテム520・余り枠シリーズ③）

正は [`flow.json`](./flow.json)（工程ごとの保存先・成功/部分/失敗、赤＝未決・黄＝仮置き）。

```bash
cd ~/git-repos && set -a; source .env.jarvis_private; set +a
python3 scripts/jarvis_minutes_714_trial.py trial            # 直近の scan の控えで通す（書き込み・送信なし）
python3 scripts/jarvis_minutes_714_trial.py trial --sample   # 架空の見本
python3 scripts/jarvis_minutes_714_trial.py status
```

出力: `~/.jarvis_state/714/`（`runs/<run_id>/result.json` と、整理済みの会議があれば承認用 md・Notion と 312 の予定 JSON）。会議の中身を含むのでコミットしない。停止は本線と同じ。
テスト: `scripts/tests/test_minutes_714_trial.py`（架空データ・通信なし）。新しい定時は入れていない。

| 印 | 問い | 内容 | 今の扱い |
|---|---|---|---|
| 赤（未決） | Q1 | 本人の呼び名の非公開設定が Mac に無い | 候補は全部保留 |
| 黄（仮置き） | Q2 | 整理はいつやるか | 頼まれた時 |
| 黄 | Q3 | Notion の置き場 | 全部 _Inbox |
| 黄 | Q4 | 人に見せる候補の範囲 | 試運転は直近14日・5件 |
| 黄 | Q5 | 朝の候補の知らせ方 | 知らせない |

選択肢は `flow.json` の `decisions`。
