# 715 家族会議週次係

ID: **715**。コーチング支援室（700）。2026-10-19 新設。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/715](https://jarvis-dashboard-amber.vercel.app/agent-team/715)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

## 1. 役割

- やること: 日曜の家族会議後（21:30）に、Genspark AI Meeting Notes（Speakly 同一ストア）の議事録を
  Drive へ MD 保存 → NotebookLM「家族会議」1ノートへソース追加 → Studio で週次インフォ生成 →
  **Notion 当日ページの旧週ブロックを削除 → 末尾へ「インフォ → 議事録要約」の順**で挿入 → Slack 報告。
- 議事録要約の本文は全エージェント共通の型 [`52_議事録のまとめ方`](../../52_議事録のまとめ方_20261029.md)（「家族会議の場合」も）で仕上げてから載せる。自動では Gemini が仕上げ、失敗時は元の要約
- **複製前提**: 松野さんの前週複製では旧週のインフォ／議事録が残る。当該週以外の
  `週次インフォグラフィック（旧日付）` / `Genspark 議事録要約（旧日付）` を自動削除してから入れる
  （当該週の見出しは残す＝再実行しても二重挿入しない）。
- やらないこと:
  - Notion 日付ページの複製・アジェンダ編集（**松野さん担当**）
  - 週ごとに NotebookLM ノートを増やす（**1ノート固定**）
  - 過去週・他ソースをインフォに混ぜる（当該週議事録＋マスタースタイルのみ）
  - 議事録 MD を Notion の添付だけで済ませる（**ページ内本文が正**）

## 2. 動き出す合図

- [x] 時間: **日曜 21:30**（launchd `com.matsunoma.friday.family-meeting-weekly`）
- [x] 見回り: **月曜 07:00** `--retry`（未完了時のみ）
- [x] 人依頼: 「家族会議の議事録とインフォ付けて」（`--date` / `--meeting-id`）
- [x] 変化: 枠切れ・Studio 失敗・ページ未作成 → `#ops`

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| CLI | ○ | `gsk meeting`／Notion REST／Playwright（Studio） |
| 秘密 | ○ | `GSK_API_KEY`・`NOTION_API_TOKEN`（`.env.jarvis_private`） |
| 対外送信 | × | しない（Slack 内部報告のみ） |

**人が確かめる**: Notion ページの複製・アジェンダ。話者名の最終確認（自動補正は要確認フラグ付き）。

## 4. 報告先

| 種別 | 行き先 |
|---|---|
| 完了 | Slack `#report`（**松野への情報共有のみ**。判断・依頼は書かない） |
| 失敗・枠切れ | Slack `#ops`（原因・進み・「次:」を短く） |
| 要手当て | Slack **`#ai-hub`【要手当て】**（下の「失敗の拾い方」。同じ原因は1回だけ） |
| Jarvisへの依頼・確認 | Slack **`#ai-hub`**（`#consult` は松野の要判断専用） |
| 正本 | Notion 家族会議 `(YYYY/MM/DD)` ページ／Drive `13_家族会議_週次/` |

### 失敗の拾い方（2026-11-09 松野さん要望）

10/25・11/1・11/8 と3週続けて `#ops` だけに出て、誰も拾わないまま議事録が入らなかった。
そこで、人かAIの手当てが要る失敗は、番頭さん・ホークが見ている `#ai-hub` に【要手当て】で出す。

| 原因（自動判定） | `#ai-hub` に出す時点 | 次の一手 |
|---|---|---|
| 当週の会議が無い／家族会議候補が無い | 正常終了。Slack には出さない（heartbeat は `zero`） | 「今週は家族会議なし」と記録。Genspark の取得自体が失敗した場合は従来どおり失敗 |
| Notion 当日ページ未作成 | 日曜の初回失敗ですぐ | 松野さん: 前週複製→再実行 |
| Genspark 認証切れ（401） | 日曜の初回失敗ですぐ | 松野さん: Mac で `gsk login`→再実行 |
| Genspark クレジット不足（`gsk` は API 利用扱いで残高を使う） | 日曜の初回失敗ですぐ | 松野さん: クレジット補充→再実行 |
| 当日の録音が見つからない | 日曜の初回失敗ですぐ | 松野さん: 録音確認、あれば `--meeting-id` |
| NotebookLM／Studio／Notion API／不明 | 月曜07:00 `--retry` でも失敗したとき | Jarvis / Miss Lemon: Mac で手当て |

- 挿入後に見出し2つを読み直し、無ければ失敗扱いにする（入ったつもりで入っていない、を拾う）。
- 成功時の `#report`【報告】715 に「解決: #ai-hub【要手当て】（原因）」の行が付く。これが解決確認の根拠。
- 役割分担（`55_` の範囲内。新しい定期処理は増やさない）:
  - **番頭さん**: 既存巡回で【要手当て】スレを拾い、`#report`【報告】715 が出たかを見てスレで解決確認。
    月曜11:50の巡回で、前日分の【報告】715 も【要手当て】715 も無いとき（Mac 停止などで何も出ていない）は、松野さんへの報告に1件入れる。
  - **ホーク**: 朝6:15の確認で【要手当て】715 を Todoist「AIエージェントチーム」へ起票（担当・次回確認日）。完了は `#report` の成功報告リンク付きで。
  - **Jarvis / Miss Lemon**: AI側の原因のとき Mac で手当てし、同じスレで報告。

### Slack 書き出し（FRIDAY／Jarvis 共通）

正本: [`38_Slack書き出し_FRIDAY_Jarvis_20261018.md`](../../38_Slack書き出し_FRIDAY_Jarvis_20261018.md)

## 5. 実行ファイル

| 用途 | パス |
|---|---|
| オーケストレータ | `scripts/friday_family_meeting_weekly.py` |
| Notion 操作 | `scripts/friday_notion_ops.py` |
| 議事録 MD | `scripts/jarvis_family_meeting_weekly.py`（既存を再利用） |
| NLM ソース追加 | `scripts/jarvis_notebooklm_add_source.py` |
| Studio | `scripts/jarvis_notebooklm_studio_run.py` |
| launchd | `launchd/friday_family_meeting_weekly_runner.sh` / `install_friday_family_meeting_weekly_launchd.sh` |
| 状態 | `.jarvis_state/friday_family_meeting_weekly.json` |
| ログ | `~/Library/Logs/friday_family_meeting_weekly/` |
| ランナーの確かめ | `launchd/friday_family_meeting_weekly_runner.sh --check`（通信・送信・ブラウザ・記録の書き込みなし。本体の `--check-config` も呼ぶ）／ `--dry-run`（Genspark と Notion を読むだけ）／ `--help`（使い方・設定・秘密の読み方）。設定は `JARVIS_PYTHON`・`FRIDAY_FAMILY_MEETING_LOG_DIR`・`FRIDAY_FAMILY_MEETING_PATH`（見本 `config/friday_family_meeting_weekly_runner.example.env`）。テスト `scripts/tests/test_friday_family_meeting_weekly_runner.py` |
| 画面 | Selenium は使わない。NotebookLM の2工程は Playwright が Chrome を既定 headless で開く（2027-01-02 に一時プロファイル・手元の頁でアップロードとダウンロードまで確認。12/27 の本番も既定 headless で通った）。ログインは専用プロファイル頼みで、切れたら人が `--headed` でやり直す |

## 6. 設計4点

| 柱 | 内容 |
|---|---|
| 入口 | Genspark `search`（前後1日）→ JST 日付＋家族語彙＋時間帯で採点。題名の家庭手がかりを優先し、題名が中立なら要約内の独立した家庭語を複数要求。業務会語（グルコン・勉強会等）の題名は除外。曖昧なら `--meeting-id`。会議詳細取得に失敗して候補を判定できない場合は、会議なしにせず失敗 |
| 確認 | ページ未作成なら停止して `#ops`（複製は人）。旧週ブロックは自動削除。二重挿入は見出しで防止 |
| 履歴 | 日付ごとに `source_added` / `infographic_png` / `notion_inserted` を保存 |
| 停止 | `config/notion_family_coaching.yaml` の `automation.enabled: false` または `FRIDAY_FAMILY_MEETING_WEEKLY_DISABLE=1` |

## 7. 改善ログ

| 日付 | 内容 |
|---|---|
| 2026-10-19 | 新設。日曜21:30＋月曜07:00リトライ。Notion複製は人担当として分離 |
| 2026-10-19 | Builder 組織図・索引・ダッシュ反映（共有 `uksxiDIzE1AEckKH`・40体） |
| 2026-11-09 | 失敗を原因で分類し、要手当ては `#ai-hub`【要手当て】へ（番頭さん解決確認・ホーク起票）。挿入後の見出し確認、`#ops` のエラー文短縮 |
| 2026-10-29 | 議事録要約を `52_議事録のまとめ方` の型で仕上げて掲載（自動は Gemini、失敗時は元の要約。松野さん了承） |
| 2026-11-14 | NLM ソース追加も Chrome 本体（`channel="chrome"`）で起動。付属 Chromium で Studio プロファイルを開くと Chrome のログインが読めず、ログアウト化していた（11/1・11/8 が停止した原因）。プロファイルは3本（ログイン・ソース追加・Studio）すべて Chrome で開くこと |
| 2026-11-14 | Genspark クレジット0で `gsk` が読めない週は、Web 画面（ログイン済みブラウザ）から要約を取り、Drive MD を元に流す手当てで 11/1・11/8 を反映（Miss Lemon） |
| 2026-12-22 | 定時の見張りで2本が 🔴 のまま残った件（アイテム71）。12/20 週は日曜・月曜07:00とも NotebookLM ソース追加の Chrome プロファイルが Google の「本人確認」画面で止まり失敗、07:59 の手動再試行で完了。launchd の終了コードは次の予定まで1のままなので 🔴 が続いた。直し: 完了時に本番・再試行の両方へ心拍 ok を書く（`_heartbeat_done`）／見張りは、失敗の回より後に書かれた ok/zero を採る／心拍と zero_ok の定時ID を収集と同じ `launchd:friday.family-meeting-weekly[-retry]` に揃えた（従来は頭がずれて空振りの心拍も効いていなかった）。12/14 朝の再試行が別の会議を拾った件は #1097 の会議ID固定で直っている |
| 2026-12-26 | 続く赤（KPI）に「失敗 2/3 回」で出た件（アイテム589）。12/20 週の失敗2回（日曜21:30・月曜07:00）と 12/21 08:02 の成功を、土曜の 314 週次が数えた写しで、新しい失敗ではない。直し: 週次稼働は、最後の回が Notion へ入れ終えた印（`# done page=`）で終わり予定回数ぶん成功していれば 🟡「直っている」／続く赤は、本人の 🟢 の後の写しを新しい赤にしない。直っていない週は今までどおり 🔴 |
| 2026-12-28 | 業務の勉強会を家族会議に誤選定した件。題名の家族手がかりを優先し、題名が中立なら要約に複数の家庭語を要求。グルコン・勉強会等の業務題名は除外。候補なしは `zero` heartbeat で正常終了し、retry の保存IDにも現行判定を適用（明示 `--meeting-id` は優先）。会議が切り替わったら前の会議に属する進み印を消し、画像ファイル名は会議ごとの識別子で分ける（既存ファイルは削除しない）。詳細取得失敗で候補を判定できない場合は失敗扱い |
| 2026-12-29 | 議事録 MD の保存（`jarvis_family_meeting_weekly.py`）: Drive の根の直書きをやめ、`NOTEBOOKLM_DRIVE_ROOT` → `config/notebooklm_studio.yaml` の `drive_root` から読む（保存先は従来と同じ）。Drive の根が無い時は、ただのフォルダを作らずに失敗にする。`--dry-run`・`--copy-dir` とテストを追加（アイテム570） |
| 2026-12-30 | 定時の見張りで2本が 🔴 のまま残った件（アイテム589）。12/27 週は業務の会を家族会議として選び、Notion の当日ページ無しで日曜・月曜とも失敗（選び方は 12/28 の #1515 で直し済み・マージは月曜の再試行の後）。直し: 再試行が「今週は家族会議なし」で終わったら、先に失敗した日曜の本番にも `zero` を書く（`_heartbeat_skip`） |
| 2026-12-31 | 12/27 の回の記録（中身は神大家グルコン）は消さずに「誤り」の印を付けた（2026-12-30 松野さん・アイテム778）。Drive `議事録/対象外/` の議事録は冒頭に注記とファイル名に `_誤り_中身はグルコン`、インフォ画像はファイル名に `_誤り_中身は12-20分`（画像の中身は前週 12/20 の内容だった）。NotebookLM の Studio の成果物は題名の頭に `【誤り・12/27の回】`。議事録のソースは、確認した時点でノートに無かった |
| 2027-01-02 | ランナーを渡しやすく（アイテム570）: Python・ログ置き場・PATH を設定へ出し（既定は従来どおり）、`--check`・`--help`・本体 `--check-config`・テストを追加。`.env` の読めない行のエラー文（値の切れ端）を `env_source.err.log` に書かない。画面なし（headless）を一時プロファイルで確認。launchd の登録・定時は変えない |

## 8. Jarvis回答（2026-10-19 #ai-hub）

| # | 論点 | 確定 |
|---|---|---|
| 1 | 前週ページ複製 | **松野さん手動**。自動化しない |
| 2 | インフォ画像 | **PNG優先**（PDFならPNG化）。Notion画像ブロックをページ末尾へ。file upload でOK |
| 3 | 話者補正 | 辞書（さあ/さー→さわ、まーくん→たまき 等）＋**要確認フラグ**。Speaker N は自動で決めない |
| 4 | 会議特定 | タイトルは自動生成。**JST日付＋家族語彙＋時間帯の採点**でよい（追加の命名規則なし） |
| 5 | NotebookLM | **1ノート固定**。2026-09-20以降も週次ソース追加の運用 |

初回ライブ解除OK（日曜21:30本線／月曜07:00 `--retry` のまま）。

## 人に渡す時に変える所

値はここに書かない（本物は `.env.jarvis_private` か GHA Secret。変数の名前の見本は `config/personal.example.env`、書き方の手本は `docs/人に渡せる作り_書き方の手本_20261212.md`）。

- Notion の家族会議のページ・自動化の入り切り … `config/notion_family_coaching.yaml`
- NotebookLM のノートと Drive の保存先 … 相手のアカウントで作り直す（ノートは1つに決める）
- 会議の曜日と時刻（日曜 21:30）… 相手の家族の予定に合わせる
- 家族の呼び名・見分けの語 … `scripts/friday_family_meeting_weekly.py` に残る（まだ変数になっていない）
- Notion のページの複製とアジェンダ … 相手の家族が用意する
- 止める … 変数 `FRIDAY_FAMILY_MEETING_WEEKLY_DISABLE`
- launchd のラベル名 … install スクリプトと plist に作った人の名前が入る。相手の名前に直す

## 入れる物の一覧

- Mac の Python 環境（runner の既定は `~/selenium_env/venv/bin/python`）と `pyyaml`・`PyMuPDF`・Playwright
- Genspark の議事録（コマンド `gsk` のログイン・鍵 `GSK_API_KEY`・残高）
- Notion の連携トークン `NOTION_API_TOKEN`
- NotebookLM を使える Google アカウント（ログインは本人が専用の窓で行う）
- launchd: `launchd/install_friday_family_meeting_weekly_launchd.sh`（日曜 21:30。月曜 07:00 にやり直し）
- Slack の Webhook
