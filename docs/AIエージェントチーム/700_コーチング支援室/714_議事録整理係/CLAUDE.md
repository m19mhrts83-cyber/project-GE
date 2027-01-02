# 714 議事録整理係

ID: **714**。コーチング支援室。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/714](https://jarvis-dashboard-amber.vercel.app/agent-team/714)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_q41qaFFwQ_pX4m6qg04oLb3H](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_q41qaFFwQ_pX4m6qg04oLb3H)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: [共有](https://flowforge-259747770348.asia-northeast1.run.app/share/HI4KOYwORPb7ZG1d)（flow_q41qaFFwQ_pX4m6qg04oLb3H）

## 1. 役割

- 段階: **運用**（2027-01-02〜）。整理は頼まれた時だけ・本番の書き込みは1件ずつ本人の了承・定時は足さない

- やること: 新規録音のスキャン → Notion 残し候補の提案（直近14日・5件。見送った会議は二度と出さない）→ 了承の時に内容別の置き場の案を出し、本人が選んだ先に子ページ＋ Obsidian 1行索引。Action Items は `jarvis_todoist_sb_propose` に委譲。
- 仕上げ: Notion に載せる議事録は、全エージェント共通の [`52_議事録のまとめ方`](../../52_議事録のまとめ方_20261029.md) で仕上げてから載せる。チャットへの返しは従来どおり3行要約＋宿題
- やらないこと: 全文常時ミラー、家族会議の Inbox 流用、無言の Notion 作成・Todoist 起票。

## 2. 動き出す合図

- [x] 人が頼む: 「議事録整理して」
- [x] パートナー確認前半のついで（失敗しても止めない）
- [x] 朝オープン相乗り（launchd soft-fail 想定）。scan で控えに残すだけで、松野さんには知らせない（Q5・2027-01-01）
- 整理（52_の型の下ごしらえ）は頼まれた時だけ。定時は作らない（Q2・2027-01-01）

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| CLI | ○ | curate / genspark fetch / notion API |
| 秘密 | ○ | `GSK_API_KEY`・`NOTION_API_TOKEN`（jarvis_private） |

**人が確かめる**: Notion に残すかの了承。対外送信はしない。

## 設計4点

| 柱 | 内容 |
|---|---|
| 入口 | Genspark list ＋ JPR 未処理 |
| 確認 | 提案のみ。了承後 apply |
| 履歴 | `.jarvis_state/meeting_minutes_curate.json` ＋ `~/.jarvis_state/714/`（試運転の記録・apply の報告 md） |
| 停止 | `disabled` / `JARVIS_MEETING_MINUTES_CURATE_DISABLE=1` |

## 4. 報告先

| 種別 | 行き先 |
|---|---|
| 提案 | チャット／必要なら Slack `#report` |
| 正本 | Notion。置き場は了承の時に内容別の案から本人が選ぶ（一覧は非公開 `config/meeting_places.private.json`。無い・当たらない時の案は電話・面談 `_Inbox`）。apply は承認した回の案（または `--place` で本人が選んだ先）へ作る。消えた・読めない時は書かない |

### Slack 書き出し（FRIDAY／Jarvis 共通）

| ch | いつ |
|---|---|
| `#report` | 完了・定型・生存確認 |
| `#consult` | 要判断。末尾「次の担当」3行必須 |
| `#ops` | 障害・失敗・枠切れ |

`#consult` 末尾: `次: Grokで続行 | 大佐に依頼 | 人判断のみ` ＋ `担当メモ` ＋ `橋渡し`  
正本: [`38_Slack書き出し_FRIDAY_Jarvis_20261018.md`](../../38_Slack書き出し_FRIDAY_Jarvis_20261018.md) · [`36_`](../../36_Slack_consult手渡し_次の担当_20261018.md)

## 7. 改善ログ

| 日付 | 内容 |
|---|---|
| 2026-10-17 | 新設。Stage A/B 実装 |
| 2026-10-29 | 議事録の型に従う一文を追加（正本は共通の `52_議事録のまとめ方`、Notion に残す議事録すべてが対象、松野さん了承） |
| 2026-10-17 | Builder 組織図反映確認（コーチ・俯瞰室・共有 `uksxiDIzE1AEckKH`・38体） |
| 2026-10-17 | `flow.md` を614型に拡充（人了承ゲート明示）。FFノードは次波 |
| 2026-11-15 | 松野さん依頼で手動整理（Claude Code）。所要45分〜4時間の録音を会議候補とし、既存Notionと突合して未登録5件を52_の型で作成。置き場は内容別（互助会／DB_マサハル／子供コーチング中学校説明会）。家族会議は除外。社内業務電話（10/6）は本人了承後に電話・面談 _Inbox へ（計6件）。state `saved` に記録 |
| 2026-12-08 | 話者の声紋照合 PoC（未組み込み）。`gsk meeting` は時刻・音声・付け替え名を返さないと確認。公開音声で ECAPA を検証（`docs/話者声紋照合_PoC_20261208.md`・`scripts/jarvis_speaker_id_poc.py`）。実録音は画面エクスポート1本待ち |
| 2026-12-08 | apply で Notion/Obsidian に載せる直前に音声入力の読み替え辞書（`scripts/voice_fix.py`）を当てる。confirmed だけ置換、proposed は数えるだけ、prepared の原文は残す（`../../音声入力_読み替え辞書_20261208.md` §5） |
| 2026-12-24 | 人に渡せる形に（アイテム570）。家族の呼び名・取引先・物件の名前をコードから外し `MEETING_MINUTES_FAMILY_TERMS`／`MEETING_MINUTES_PARTNER_TERMS`（.env.jarvis_private）へ。Python・Obsidian 索引・Notion YAML の場所も設定で変えられる（既定は従来どおり）。使い方は `scripts/jarvis_meeting_minutes_curate.py` 先頭 docstring、テストは `scripts/tests/test_meeting_minutes_curate.py`。画面は使わない（gsk CLI と Notion HTTP だけ） |
| 2026-12-30 | 試運転版（アイテム520）。`scripts/jarvis_minutes_714_trial.py`（書き込み・送信なし）を追加し、`flow.json` を実物と照合。未決・仮置きは `TASK.md` と `flow.json` の `decisions` |
| 2027-01-01 | 松野さんの答え Q1〜Q5（アイテム520・大佐経由）を反映し、段階を 設計中→製作中。Q1 本人の呼び名は設定あり（大佐が作成）／Q2 整理は頼まれた時だけ／Q3 了承の時に内容別の置き場の案（試運転は案をファイルに出すだけ）／Q4 14日・5件＋見送りを `~/.jarvis_state/714/skipped.json` に記録して二度と出さない（試運転の `skip`／`unskip`／`skipped`）／Q5 朝は知らせない。dry-run のまま |
| 2027-01-01 | 二重保存の確かめ（アイテム520・bugfix）。試運転が置き場の案の前に、同じ会議らしいページを Notion から読むだけで探し「既にある恐れ・見送りの候補」と出す。読めない置き場は番号で出して未確認にする（`scripts/jarvis_minutes_714_dup.py`・`TASK.md`） |
| 2027-01-02 | 通し dry-run で出た apply の5点を直した。案の置き場へ作る（当たらない時の案は `_Inbox`）／番号は試運転の番号（書く時は `--run` 必須、`--id` も可）／見送りの控えと強い二重は対象外／表・箇条・トグルを Notion のブロックに／題は本文の見出し（録音の題は本文の先頭） |
| 2027-01-02 | PR #1745 の点検を反映。番号は承認待ちだけ書ける／置き場は承認した回の案を使い、消えた・読めない時は書かずに止める（書く時は `--run` か `--id`＋`--place`）／Notion に断られた時は `failed` と理由を残して再実行できる／`_Inbox` の id が空なら書く前に止める／太字の多い行は分け、子も含め1000ブロック超は止める |
| 2027-01-02 | 通しと本番1件（題・置き場・ブロックの読み戻し一致）を確認して**運用へ**（松野さん「整理済み1件で通してから運用へ上げる」）。整理は頼まれた時だけ・本番の書き込みは1件ずつ本人の了承・定時は足さない。apply の報告 md は `~/.jarvis_state/714/` へ書く形に直した |

## 714→312（2026-11-22承認）

議事録整理と本人TODO抽出を同時に行い、Notion保存成功後だけ312へ。Notion了承と起票了承は別。起票はSlackで候補ごとの了承が必要。既存の朝更新は未配送候補だけを回収。手順・入力契約・停止・復旧・検証境界は [保存済み議事録から312へ](docs/saved-minutes-to-todo.md)。過去の保存済み会議は自動配送しない。

本人の呼び方と会議別話者対応はignore済み config/meeting_owner.private.json が正本（Mac の本体 checkout に作成済み・2027-01-01。中身はリポに書かない）。未確認の名前は本人にしない。話者番号・一人称・役職は、本文から本人と分かる根拠の引用があるときだけ owner_inference として本人候補にでき（個別了承は必須）、根拠が弱ければ保留。確認済みの他人は除外し、判断理由・設定版を候補に記録する。

## 人に渡す時に変える所

値はここに書かない（本物は `.env.jarvis_private` か GHA Secret。変数の名前の見本は `config/personal.example.env`、書き方の手本は `docs/人に渡せる作り_書き方の手本_20261212.md`）。

- 本人の呼び名と話者の対応 … 見本 `config/meeting_owner.example.json` から、非公開の `config/meeting_owner.private.json` を作る
- 家族・取引先の見分けの語 … 変数 `MEETING_MINUTES_FAMILY_TERMS`・`MEETING_MINUTES_PARTNER_TERMS`
- 議事録の置き場 … `config/notion_phone_meeting.yaml`（相手の Notion の場所・_Inbox）と、内容別の置き場の一覧 … 見本 `config/meeting_places.example.json` から非公開の `config/meeting_places.private.json` を作る
- 見送りの記録 … `~/.jarvis_state/714/skipped.json`（人ごと。渡す時は空から始める）
- 読み替えの辞書 … `docs/AIエージェントチーム/音声入力_読み替え辞書_20261208.md`（相手の言い方に直す）
- 残すか・起票するかを決める人 … どちらも候補ごとの了承が前提
- 止める … 変数 `JARVIS_MEETING_MINUTES_CURATE_DISABLE`

## 入れる物の一覧

- Mac の Python 環境（runner の既定は `~/selenium_env/venv/bin/python`）と `pyyaml`
- 録音と文字起こしのサービス（Genspark。鍵 `GSK_API_KEY`）
- Notion の連携トークン `NOTION_API_TOKEN` と、書き先のページへの招待
- 本人のやることを渡す先（312。入れ方は 312 の同じ節）
- 話者の照合は試作（`scripts/jarvis_speaker_id_poc.py`。`torch`・`speechbrain` などが別に要る）。無くても動く
