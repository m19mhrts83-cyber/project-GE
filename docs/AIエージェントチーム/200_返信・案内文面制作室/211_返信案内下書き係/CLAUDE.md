# 返信案内下書き係（管理会社向け朝便）

作業を始めたら、まず `PROGRESS.md` を読む。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/211](https://jarvis-dashboard-amber.vercel.app/agent-team/211)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_gvDWblu8H38otZzGm66S4Znv](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_gvDWblu8H38otZzGm66S4Znv)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: [flow_gvDWblu8H38otZzGm66S4Znv](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_gvDWblu8H38otZzGm66S4Znv)
- 一覧・進捗: [`15_FlowForge全体系_進捗_20261010.md`](../../15_FlowForge全体系_進捗_20261010.md)
- 設計の流れ図（あれば）: [`flow.md`](./flow.md)

## 0. 置き場（二層）

| 層 | パス | 役割 |
|---|---|---|
| **運用ハブ（このフォルダ）** | admin Drive `★AIエージェントチーム/200_返信・案内文面制作室/211_返信案内下書き係/` | 設計・進捗・手順・ログ。伴走の作業フォルダ |
| **版管理ミラー** | `~/git-repos/docs/AIエージェントチーム/200_返信・案内文面制作室/211_返信案内下書き係/` | Git に載せる写し（節目で同期） |
| **下書き正本** | OneDrive `26_パートナー社への相談/{三桁}/4.送信下書き.txt` | 各パートナーへの文面。形式は `docs/draft-format.md` |
| **文脈正本** | 同フォルダ `5.やり取り.md` | 受信・送信履歴 |
| **実行コード** | `~/git-repos/scripts/` | Jarvis 既存スクリプト（秘密は `.env.jarvis_private`） |

## 1. 役割

- **やること**: 管理会社の新着・受信要約から返信文を起案し、OneDrive `4.送信下書き.txt` に正本保存。**朝便の知らせは Slack `#ai-hub` が本線（同一JST日に1回）**（Todoist／Dashboard は補助）
- **やらないこと**: 了承前の対外送信／815オプチャへの返信／原価見積Aの相手提示／秘密の再掲／勝手な Todoist complete／Slack に下書き全文を載せる

## 2. 決定事項（2026-10-11）

| 項目 | 決定 |
|---|---|
| 実行環境 | **本線: GHA＋Graph**。FlowForge 定義は参照のみ（`flow_gvDWblu8H38otZzGm66S4Znv`）。Mac は保険 |
| 取込 | 既存 Gmail API（`gmail_to_yoritoori`）＋ `5.やり取り.md` |
| 下書き正本 | 経路別: Gmail=`4.送信下書き.txt`（1行目=`件名：`）／LINE=`4.LINE送信下書き.txt`。Gmailトレイは正本にしない |
| From | estate。既存スレが m19m のときだけ例外 |
| 見積 | 退去・修繕・見積・請求時は提示用B確認。Aは相手に出さない |
| 終了報告（本線） | Slack `#ai-hub`（起案・要確認あり、同一JST日に1回）。迷い=`#consult`／失敗=`#ops` |
| 作業トラッキング（補助） | Todoist（オーナー確認／進行中）＋ Jarvis Dashboard |
| 送信ゲート | 人が「これで送ってOK」と言うまで送信しない。本フローに送信ステップを置かない |
| 定期実行 | **Phase3 本線: GHA** `jarvis-reply-draft-211.yml`（07:30 JST・Graph）。Mac launchd は保険 |
| 再利用 | `jarvis_reply_draft_211.py`（入口）／`jarvis_night_triage.py`／`jarvis_slack_webhook_post.py`／`jarvis_todoist_pm_status_footer.py` |
| LINE送信 | 人間が iPhoneミラーリングで貼付。記録は `line_clip_send.py --record-only`。OA Bot は受信のみ（pushしない） |

連携詳細: `docs/setup-connectors.md`  
下書き形式: `docs/draft-format.md`

## 3. 動き出す合図

- [x] 人が頼む（伴走・手動パイロット）
- [x] 手動朝便（Phase2: `--morning`）
- [x] 時間（毎朝 7:30 — Phase3 GHA／Mac 保険）
- [ ] 何かが届いたら（将来）

## 4. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| チャット・検索 | ○ | 方針・承認 |
| Gmail / Todoist API | ○ | 取込・起票・通知（既存スクリプト） |
| OneDrive ファイル | ○ | `5.やり取り.md` 読／`4.送信下書き.txt` 書 |
| ブラウザ送信 | × | 送信は人 |
| Mac版LINE | × | CHRLINE 競合のため起動しない |

## 5. 報告先

| 種別 | 行き先 |
|---|---|
| 朝便（本線・同一JST日に1回） | Slack `#ai-hub`（文面: `report_consult.md`） |
| 方針の迷い・見積B待ち判断 | Slack `#consult` |
| 起動・投稿失敗 | Slack `#ops` |
| 補助 | Todoist／Dashboard／伴走中のみ Cursor チャット |

書き出しは **`【報告】211 返信案内下書き・…`**（番号＋短い役割語。「係」不要）。Webhook 表示名も `211 返信案内下書き`。

### Slack 書き出し（FRIDAY／Jarvis 共通）

| ch | いつ |
|---|---|
| `#report` | 完了・定型・生存確認 |
| `#consult` | 要判断。末尾「次の担当」3行必須 |
| `#ops` | 障害・失敗・枠切れ |

`#consult` 末尾: `次: Grokで続行 | Jarvisに依頼 | 人判断のみ` ＋ `担当メモ` ＋ `橋渡し`  
正本: [`38_Slack書き出し_FRIDAY_Jarvis_20261018.md`](../../38_Slack書き出し_FRIDAY_Jarvis_20261018.md) · [`36_`](../../36_Slack_consult手渡し_次の担当_20261018.md)

## 6. 成果物の置き場

- このフォルダ: `logs/` / `docs/` / `outbox/` / `PROGRESS.md`
- 外部正本: OneDrive `26_パートナー社への相談/{三桁}/4.送信下書き.txt` と `5.やり取り.md`

## 7. 段階ロードマップ

| Phase | 内容 | 状態 |
|---|---|---|
| 1 | 手動で正本起案＋Slack `#report`＋送信クローズ | **完了**（ミニテック Gmail／Tcell LINE・2026-10-11） |
| 2 | 管理会社複数の朝便定常＋見積B分岐 | **完了**（dry-run 検証・2026-10-11） |
| 3 | 毎朝7:30 GHA（Graph） | **実装済**（Macも継続、朝便通知のみ日次抑止） |

## 8. 作業手順（Phase 3 朝便・GHA）

```bash
cd ~/git-repos && set -a && source .env.jarvis_private && set +a
# Graph 経路（クラウド相当）
PYTHONPATH=scripts ~/selenium_env/venv/bin/python scripts/jarvis_gha_reply_draft_211.py --dry-run
# GHA
gh workflow run jarvis-reply-draft-211.yml -f dry_run=true
# Mac 保険（ローカル path）
~/selenium_env/venv/bin/python scripts/jarvis_reply_draft_211.py --morning --dry-run
```

挙動:

1. Graph で 101〜104 の `5.やり取り.md` を materialize
2. `night_triage --lane partner`（heuristic・LLM off）→ 空下書きは 211 テンプレで補完
3. 社ごと最新1件。21日超スキップ。クローズ済み案件（`config/reply_draft_211_closed.json` の folder＋through 日以前）は起案も相談も出さない。見積B無し → `#consult`
4. 起案あり → Graph PUT で正本 → Slack `#ai-hub`（同一JST日は1回）
5. 送信は人が別フロー（LINEは貼付＋`record-only`）

停止: `JARVIS_REPLY_DRAFT_211_GHA_DISABLE=1`  
Phase1 人向け: `docs/phase1-pilot.md`

### 朝便の重複防止（2026-12-28）

松野さん決定: Mac launchd と GHA は両方残す。現在の朝便通知先は `#ai-hub`。
両経路が使う `jarvis_reply_draft_211.py` は、正本保存後に既存 Supabase `sync_meta` の
`reply_draft_211:morning_slack:YYYY-MM-DD`（JST）を重複無視 INSERT で確保する。
同日2回目は朝便の hub 投稿だけを省略し、起案・正本保存・311引渡し・実行記録・heartbeat を続ける。
見積Bの相談と失敗時の `#ops` は対象外。表・列・DB関数・許可値の追加はない。

印を確認できない場合は hub 投稿を保留し、実行記録と `#ops` に失敗を残す。
投稿前に印を確保するため、確保後の停止・投稿失敗・応答不明では同日再送をしない。
復旧時は Slack の到達状況と印を人が確認する。自動で印を解除しない。
`--dry-run` は共有印の読取だけを行い、`send` / `duplicate` を表示する（印・Slack・正本は書かない）。
調査と改善案: [`docs/morning-dedup-20261228.md`](docs/morning-dedup-20261228.md)。

## 9. 改善ログ

| 日付 | 変更 |
|---|---|
| 2026-10-25 | クローズ案件の除外設定（P103_Tcell 10/23 まで）・LINE 要約の `<details>` をテンプレ引用から除去（Slack FB） |
| 2026-10-23 | 見積B待ち Slack の同一 folder／空件名の二重掲載を dedupe |
| 2026-10-09 | ビルダー候補フォルダ作成 |
| 2026-10-11 | 朝便伴走開始。既存 Jarvis スタック採用・Phase1=手動1社に決定 |
| 2026-10-11 | 終了報告を Slack `#report` 本線に変更。`report_consult.md` 追加 |
| 2026-10-11 | FlowForge クリーン版 `flow_gvDWblu8H38otZzGm66S4Znv` |
| 2026-10-11 | 運用ハブを Drive `211_…` に同期。下書き形式 `docs/draft-format.md` 追加 |
| 2026-10-11 | Phase1送信クローズ。Phase2（複数社・見積B・lookback21）＋launchd雛形 |
| 2026-10-11 | Phase3: Graph PUT＋GHA `jarvis-reply-draft-211`。Mac launchd は保険 |
| 2026-10-18 | Slack書き出し＝番号＋短い役割語（`【報告】211 返信案内下書き`。「係」不要） |

## 人に渡す時に変える所

- やり取り取込・送信（`gmail_to_yoritoori.py`／`yoritoori_send.py`）: `GMAIL_ESTATE_EMAIL` は自分の送信者判定・認可案内・送信時のログインヒント、`GMAIL_ADMIN_EMAIL`・`JARVIS_M19M_ADDRESS` は自分の送信者判定。既存の変数を共用する。
- 読取は `scripts/jarvis_personal_config.py`。環境変数を優先し、未設定・空なら `JARVIS_ENV_FILE` → リポ直下 → `~/git-repos` の `.env.jarvis_private`。実値の既定は持たない。引き渡し先では非公開の設定に自分の値を入れる。

書き方の手本: [`docs/人に渡せる作り_書き方の手本_20261212.md`](../../../人に渡せる作り_書き方の手本_20261212.md)。値はここに書かない（本物は `.env.jarvis_private`。変数の名前は [`config/personal.example.env`](../../../../config/personal.example.env)）。

- 変数 `OWNER_NAME` … 下書きの末尾の署名に入る名前
- 変数 `GMAIL_ADMIN_EMAIL` … 夜の取込で使う管理者 Gmail のアドレス（トークンから分からない時の代わり）
- 本文のひな形 … `scripts/jarvis_reply_draft_211.py` の `_template_draft`（管理会社向けの控えめな定型）を相手の言い回しに
- GHA … Graph（OneDrive）・Gmail・Slack の Secret を相手の物に（`.github/workflows/jarvis-reply-draft-211.yml`）
- 変数 `JARVIS_REPLY_DRAFT_211_GHA_DISABLE` … `1` で GHA 側を止める
- 未確認: 分類に使う KURASHIFT の区分を相手が使わない場合の振り分け

## 入れる物の一覧

- 対象の Gmail スクリプトと同じリポの `scripts/jarvis_personal_config.py`（標準ライブラリのみ）。Gmail 側の追加依存は `215_kamiooya/C1_cursor/1b_Cursorマニュアル/requirements_gmail.txt`。
- 非公開設定: 上記の環境変数。`config/personal.example.env` は名前と用途の見本で、値は空。Mac では `~/git-repos/.env.jarvis_private` も読める。送信の前には従来の人の了承が必要。

- Python 3.11 と `pyyaml`・`google-api-python-client`・`msal`・`requests`
- GitHub Actions（`jarvis-reply-draft-211.yml`）と、その Secret（Graph・Gmail・Slack）
- 送信前の品質チェック 311（下書きを渡す先。同じ「入れる物の一覧」を参照）
- 動作確認: `python3 scripts/jarvis_reply_draft_211.py --help`
