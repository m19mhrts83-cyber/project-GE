# TASK — 611 リソース制約・配車係【運用】

| 項目 | 値 |
|---|---|
| task_id | item-520-611-production |
| agent_id | 611 |
| executor | codex（Orcaの大佐から派遣） |
| status | done（2026-12-29・実装とローカル検証完了。PRチェックを確認して大佐へ渡す） |

## 今回の依頼・完了条件

12/29松野さん決定「上げる（週1で枠の表をSlackへ・頻度は案だけ）」を反映する。

- [x] registry・flow.json・CLAUDE.md・READMEを運用へ。試運転3回連続okとPR #1431・#1434・#1550のマージを前提とする。
- [x] `scripts/jarvis_resource_611.py run` を追加。sync_metaの専用キーとSlackだけを出口にする。
- [x] 本番のsync_meta列は読取で照合、Slack #ops・#consultの指定先設定を確認（投稿・DB書込なし）。表・許可値・DB関数の変更なし。
- [x] テスト・実データdry-runの結果を下に記録。PRチェックは大佐へのworker_done時に報告する。
- [ ] 定時登録はマージ後に大佐（今回の作業範囲外）。初回本番の投稿・保存を確認する。

## 定時と出口

- 案: **毎週土曜09:00 JST**（既存flowの曜日・時刻）。Orcaで `cd ~/git-repos && python3 scripts/jarvis_resource_611.py run` を呼ぶ。新規のlaunchd・GHA登録なし。
- 毎週 #opsへ枠と頻度案の件数。減・増がある週は #consultへ社員ごとの案。週のメモは `sync_meta` の `resource_611_weekly_memo`。
- 実行記録・全社員の頻度表は `~/.jarvis_state/611/`。月曜始まりで週ごとに結果を固定し、成功済み出口を再送しない。送達不明は人が照合する。
- 頻度は案だけ。Cursor月の8日以内の控えは参考値（仮置き）。1/6〜1/9の `partial` 見込みは失敗扱いにしない。
- 未決の残り: Cursor8日基準の正式判断、n05返事の保存、レビュー入口の運用、採用済み判断の自動適用。今回実装しない。

## 検証結果

- 611の試運転＋運用口: テスト29件OK。週次の重複防止、失敗した出口だけの再試行、送達不明時の停止、停止スイッチ、partialの配信、専用sync_metaキー以外の拒否、dry-runの副作用なしを検証。
- 実データdry-run: `611-20261229-231854`、status=ok、社員22件、減1・増0・据置21、未確認0・失敗0。
- 本番のsync_meta列はGET 200、Slackのops/consult指定先あり・代替先なしを読取確認。
- 実投稿・DB書込・定時登録は行っていない。配信の初回実確認はマージ・大佐の登録後。

---

## 以前の実装 第1弾（履歴）

| 項目 | 値 |
|---|---|
| task_id | 611-impl-1 |
| agent_id | 611 |
| executor | 実装は全エージェントの使用量を見て決める（2026-11-05 訂正）。ミスレモン（Claude Code）でも Codex でも可。ローカルログの確認は Mac 上で動かす必要がある |
| status | review（2026-11-06 ミスレモン実装。下書き PR・松野さんの判断待ち） |
| 依頼者 | 松野さん（2026-11-05 に「611の実装を渡す」を選択） |

## 依頼

使用量の集計を作る。動きA（週次の使用状況リサーチ）の材料づくり。**第1弾は「集計できるかの確認」と、できる範囲の集計まで**。配車案の自動投稿（動きB）は次の弾。

## 読むファイル

- [`flow.md`](flow.md) の §3 動きA、§4 実装の切り出し 1・2
- `scripts/jarvis_cursor_usage_watch.py`（Cursor。目視％の手入力、閾値 70%／90%）
- `docs/AIエージェントチーム/49_共通ルール_AI使用量と入力_20261024.md`
- `docs/AIエージェントチーム/50_4者共通運用と品質改善_20261025.md`（4者運用）

## やること

1. Mac のローカルログから Claude Code と Codex の使用量を集計できるか確認する（保存場所・形式・取れる粒度）。**未確認**。取れないものは「手入力」と明記して結論を出す。
2. 取れる分は週次集計の関数にする。GenCode と ChatGPT モードは手入力欄だけ用意する。
3. Cursor の既存 state と合わせて 1 つの表にする。置き場は Supabase を正本とし、`.jarvis_state/ai_usage_weekly.json` は写し。**テーブル設計は台帳 DB の設計（comm_items など）と揃える。先に既存スキーマを確認し、新規テーブルを作る前に松野さんに案を出す。**
4. 週次の既存スケジュールに相乗りする（専用スケジューラは増やさない）。

## 完了条件

- 4者それぞれの「取れる／取れない」が表で分かる。
- 取れるものは週次の数値が表に入る。
- LLM を使わない（ルールだけで回る）。

## してはいけないこと

- ツールの切替・課金変更・社員の停止・作業の自動起動。
- Supabase の本番スキーマ変更を許可なしで実行すること（案を出して許可を取る）。
- 秘密の値のコミット。

## 次の一手

実装後に `#consult` へ結果を出し、松野さんが動きB（配車案の投稿）に進むか決める。

## 検証結果

2026-11-06 ミスレモン（Claude Code、Mac 上で実行）。詳細: [`output/20261106_実装1_使用量集計の結果.md`](output/20261106_実装1_使用量集計の結果.md)

- 取れる: Claude Code（トークン・枠到達。％は無し）、Codex（トークン＋5時間／週次％）。取れない＝手入力: Cursor・GenCode・ChatGPT モード（Claude の％も手入力欄あり）
- `scripts/jarvis_ai_usage_weekly.py` を追加（LLM なし）。直近7日のドライランで Codex 週次 63%、Claude 枠到達3回を確認
- 週次は 314 の土曜 runner に相乗り（失敗しても 314 は止めない）。Supabase へは未送信
- テスト: `python3 -m unittest scripts/tests/test_ai_usage_weekly.py` → 4件 OK
- 2026-11-09 Supabase 確認: 使用量テーブルは無し。新テーブルは作らず既存 `metrics`（metric/entity/recorded_at 一意）＋`sync_meta` に載せる形に変更（スキーマ変更なし）
- 2026-11-09 Cursor 自動取得を追加（`scripts/jarvis_cursor_usage_fetch.py`、314 runner に相乗り、失敗しても手入力値を残す。テスト4件）。手入力: Claude 7%・Cursor 37%/1%・Grok Bot 96%（誤り。正は使用 3.6%＝残り 96.4%）
- 2026-11-09 夜: Playwright のブラウザは Google ログインで「安全でない」と弾かれたため、普通の Chrome を専用プロフィール（`.jarvis_state/cursor_usage_chrome/`）＋リモートデバッグで起動して読む方式に変更
- 未了: Cursor 取得用プロフィールへの初回ログイン（松野さん、マージ後に `--login`）、（2026-11-09 了承済み: 週次 runner に `--push` を付けた）、ChatGPT・Genspark の％の取り方

---

## 実装 第2弾（611-impl-2・2026-11-10 松野さん「実装進めて」）

- 動きB（配車案）: `scripts/jarvis_ai_dispatch_suggest.py`＋テスト 7 件
- ルール: 磨き上げ・設計＝チャッピー固定／お金まわり＝ジャービスか Codex／実装・文書・点検＝週次％が低い順（90% 以上とクレジット切れは外す、同点は Codex→ミスレモン→ジャービス→フライデー）／ログインが要る作業は Mac launchd と注記／渡し票の依頼が空なら「書いてから」
- 出力はファイルだけ（dry-run）。#consult 投稿は `--post`、松野さんが文面を OK するまで使わない
- 入力元: まず A（手動で TASK.md を指定）、慣れたら C（土曜に queued をまとめて）。2026-11-10 松野さん
- 2026-11-10 改善（松野さん「1〜6直して」）: ①まとめて出すと 1 件ごとに仮の消費 +15% を見込んで分散 ②実行中・定期実行は「現担当のまま」 ③ツール固定（314＝Claude 定期、617＝ジャービス）④対外送信の注意 ⑤種類に「運用・定期」を追加（executor・トリガー欄も見る）⑥手入力値の取得日と 7 日超の「古い値」。番号付き 1 投稿＋「そのまま貼る依頼文」

## 実装 第3弾（✅ で自動起動・317 とつなぐ。2026-11-10 松野さんが決定カードで選択）

- `scripts/jarvis_dispatch_launch.py`（テスト 9 件）。317 の巡回から呼ぶ。手順は [`44_`](../../44_コメント常駐起動_317_20261022.md) の末尾
- 配車案の `--post` で `.jarvis_state/dispatch_queue/<配車ID>.json` を残し、投稿に「配車ID」を入れる
- 未了: `JARVIS_DISPATCH_LAUNCH_ENABLE=1` の有効化（最初の 1 件を松野さんに見せてから）、SLACK_BOT_TOKEN でスレッド返信できるかの確認、`claude -p`／`codex exec` の権限設定の実地確認

## 使用量の見張りと是正（2026-12-06 松野さん「使用量の把握は最重要」）

- 目的: ①使用量の取り込みを毎日見張り、おかしい時は是正の一手まで出す ②使用量にまつわる判断と結果を判断ログに貯め、改善のサイクルを回す
- 実装: `scripts/jarvis_ai_usage_watch.py`（AI なし）＋テスト `scripts/tests/test_ai_usage_watch.py`
- 工程:
  1. プログラム（launchd `freshness_watch_runner.sh`・毎日 08:20／18:20）: 4者の枠を snapshot と同じ口で読む（直接読めない者は1回だけ読み直す）、Cursor の Chrome 取得の state、ホークの読み（Grok Bot アプリ・cursor.com の古い方を捨てず、測った時刻の新しい方）、`/ai-usage` の最後の写しを読む
  2. プログラム: (a) 古さ (b) 取得の失敗 (c) ペース超過 (d) 方針の線 (e) 写しの停止 を判定
  3. 外部サービス（Slack #ai-hub・既存 Webhook の口）: 1件1〜2行＋次の一手（コマンドは1コマンド1ブロック）。同じ問題は1日1回、段階が上がれば再掲、直ったら復旧1行。投稿に失敗したら状態を進めず次の回にもう一度
  4. プログラム（Supabase owner_decisions・surface=`ai_usage_watch`）: 警告・復旧をボットの判断として1行ずつ（idem_key で重ねない）。状態は `~/.local/state/ai-usage/watch_state.json`
  5. 人間／ボット: 次の一手で動き、`--respond <キー> --by owner|<ボット名> --did '…'` で1行（理由は本人の言葉の時だけ `--reason`）
  6. プログラム（土曜 9:00 の 314 週次 runner）: `--weekly --push --post` で件数・原因の多い順・直るまでの時間・繰り返し・直し候補1〜3行。sync_meta `ai_usage_watch_weekly`、警告があった週だけ #ai-hub → 閾値・手順の直しは松野さんが決めて 2. に戻す
- 成功／部分成功／失敗: 投稿と記録の両方できた＝成功。投稿できて記録が soft-fail＝部分成功（stderr とログ `~/Library/Logs/jarvis_ai_usage/watch.log`）。投稿できない＝失敗（exit 1・次の回にもう一度）
- 未確認: launchd 上での初回の実投稿（マージ後の 18:20 か翌 08:20）、`/ai-usage` 画面への週次の表示（今は sync_meta だけ。画面は別作業）

## 試運転（アイテム520・余り枠シリーズ③・2026-12-26）

- 依頼: 週次フローの試運転版（dry-run）。手順は [CLAUDE.md](./CLAUDE.md) §6b
- [x] `python3 -m unittest scripts/tests/test_resource_611_trial.py` が通る
- [x] `~/.jarvis_state/611/` に run の記録（`611-20261226-202542`・partial: レビューと判断の記録を読んでいないため）
- [ ] 未決の問い（`flow.json` の `decisions` Q1〜Q6）を松野さんが決める

## Cursor 月の控えの扱い（アイテム520・2026-12-28）

- **仮置き（黄）**: 控えが8日以内なら ok（土曜の週1取得＋余裕1日）。8日超・控えなしは partial
- 参考値は頻度の減・増の根拠にしない。詳しくは [CLAUDE.md](./CLAUDE.md) §6b

## 以前の完了タスクの記録（2026-11-01）

以下は `ai-usage-management-20261101` の調査完了記録です。上の `611-impl-1` とは別タスクとして保持します。

### TASK — 611 リソース制約要約係

- task_id: ai-usage-management-20261101
- agent_id: 611
- executor: codex
- status: done
- started_at: 2026-11-01T10:03:42+09:00

#### 依頼・完了条件

Codex、Claude Code、Cursor、Gensparkの本人契約、請求／補充日、短期・週次制限、残量を一次資料で調べ、確認済み／旧記録／未確認を区別してObsidian正本へ保存する。既存OGDスクリプトで対象ノートのみ同期し、成否を確認する。契約・課金設定は変更しない。

#### 確認状況

- Codex: Plus、5時間4%使用、週次89%使用（ツール取得時点）。
- Claude: Pro月額、11月23日更新、週次97%、水曜7時リセット、使用クレジットOFF。ブラウザと領収書を確認。
- Cursor/Genspark: Chrome拡張機能のUIが自動操作を阻害。ユーザーへ解除依頼済み。既存記録も参照中。

#### 成果物・検証結果

- 完了: /Users/matsunomasaharu2/Documents/500_Obsidian_r1/03_Literature Note(まとめノート)/仕事術・AI連携/20261101_AIエージェント使用量管理_Codex_Claude_Cursor_Genspark.md
- 既存OGDプログラムの実行成功: uploaded=1 updated=0 already_ok=0 missing_local=0。iPhoneでのPull確認は未実施。
- 社員outputに一次確認記録、CLAUDE.mdに参照を追加。
- 契約／課金／リセット権／本番頻度は未変更。
- 未確認: Codex月額更新日・実請求額、Cursorの税等、Genspark次回年額。本人へCodex更新日を確認中。

#### 追加質問への対応 2026-11-01T10:11:58+09:00

Codexの月額更新日を本人請求画面で11/25と特定。Claude週次回復は契約開始日と独立、Codex曜日変更は未確認。主担当曜日を分ける案を正本へ追記。課金変更・リセット権使用は行わず。
- 2026-11-10 訂正: Grok Bot 週次は使用 3.6% が正（自動取得と一致）。GenCode はクレジット切れ（残り 0）→ 手入力欄 `gencode` に 100%＋メモで記録。次の土曜の週次で Supabase にも入る
