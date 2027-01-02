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

## 2027-01-01 Q1〜Q5 の答え（アイテム520・大佐経由）

段階は 設計中→製作中。dry-run のまま（送信・削除・Notion／本番の表への書き込みなし）。

| 問い | 答え | 中身 |
|---|---|---|
| Q1 | A | 本人の呼び名の非公開設定は作成済み（`config/meeting_owner.private.json`・中身はリポに書かない） |
| Q2 | A | 整理（下ごしらえ）は頼まれた時だけ。定時は作らない |
| Q3 | B | 了承の時に内容別の置き場の案を出す。試運転は案を手元のファイルに出すだけ |
| Q4 | B | 直近14日・5件＋見送った物を記録して二度と出さない（`~/.jarvis_state/714/skipped.json`・本人だけ読める） |
| Q5 | A | 朝の候補は知らせない |

```bash
python3 scripts/jarvis_minutes_714_trial.py skip 2            # 直近の試運転の 2番を見送り
python3 scripts/jarvis_minutes_714_trial.py skip --id <会議ID> --reason "本人の言葉"   # 理由は本人が言った時だけ
python3 scripts/jarvis_minutes_714_trial.py unskip --id <会議ID>
python3 scripts/jarvis_minutes_714_trial.py skipped
```

残り（本番の前に）:
- 置き場の一覧 `config/meeting_places.private.json`（見本 `config/meeting_places.example.json`）を作る。無い間の案は全部 _Inbox
- apply が了承の時に選んだ置き場へ作る所（今の apply は _Inbox だけ）
- 整理済みの会議で一度通す（今は整理待ちで止まる）

## 2027-01-01 置き場の一覧と試運転（アイテム520）

- `config/meeting_places.private.json` を作成（Mac の本体 checkout・git 管理外・Notion は読むだけ）。`_Inbox` は試運転が選択肢に自動で足す
- 整理待ちの件にも、題と要約だけの仮の置き場の案を付けるようにした
- 残り: 一覧の一部の置き場は `NOTION_API_TOKEN` の連携から開けない（404）。apply が選んだ置き場へ作る前に、招待するか置き場を見直す。データベースの置き場（`parent_type: database`）は作り方が違う

## 2027-01-01 二重保存の確かめと読めない置き場（アイテム520・bugfix）

- 試運転は置き場の案を出す前に、同じ会議らしいページを読むだけで探す（`scripts/jarvis_minutes_714_dup.py`）。見る所は置き場の直下・`_Inbox`・Notion の検索（題・日付）
- 当たれば「既にある恐れ・見送りの候補」とリンクを出す。**強**＝会議ID／同じ会議名／似た題／Genspark の作成時刻、**弱**＝題の日付だけ（人が確かめる）。見送りは本人の指示まで記録しない
- 読めない置き場は「読めない置き場: n か所（番号）」と出し、確かめは未確認にする。404 は「無い」ではない
- 開き方（松野さんの作業）: 読めないページを Notion で開き、右上の「…」→「接続」→ `NOTION_API_TOKEN` の連携を追加する
- 限り: 置き場の直下より深いページは、検索に出た時だけ拾う。本線の `apply` にはまだ組み込んでいない


## 2027-01-02 apply の直し（通し dry-run の指摘5点）

- 書く時: `jarvis_meeting_minutes_curate.py apply --run <試運転の run_id> --select <番号>`（承認待ちの md に出る）。別の置き場は `--place <key>`。案の置き場が消えた・読めない時は書かずに止まる
- 整理済み本文は本体 checkout の `.jarvis_state/meeting_minutes_prepared/` を読む（`prepare` で置く）
- 確かめ: `apply --dry-run` は置き場・題・ブロックの形だけ出して何も書かない。データベースの置き場へ作る所は本番未確認

## 2027-01-02 運用へ（アイテム520）

- 答え: 「整理済み1件で通してから運用へ上げる」。通し（試運転 → 整理 → 承認待ち → 本番1件 → 読み戻し → 312 の承認カード）を確認した
- 動き方は今の決まりのまま: 整理は頼まれた時だけ・本番の書き込みは1件ずつ本人の了承・定時は足さない
- apply の報告 md は `~/.jarvis_state/714/<日付>_applied.md`（本体 checkout に残さない）
- 未決: 二重の恐れが強い会議を本人の判断で書く手段は作っていない（要るかは未決）
- 未確認: データベースの置き場へ実際に作れるか／置き場の見分けの語の見直し
