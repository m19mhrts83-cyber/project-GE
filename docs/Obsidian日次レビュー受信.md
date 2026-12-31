# Obsidian 日次レビュー・双方向連携

- 更新: 2026-11-12
- 実装ブランチ: `codex/obsidian-bidirectional-20261112`
- 状態: 2026-11-12にAPI・DB・Mac worker・GAS初回監視まで設定済み。2026-11-13、月別日付ノート保存へ変更。

## 全体構成

```text
ChatGPT private tools
  ├─ 読取: search_vault_notes / get_vault_read_result / get_vault_note_excerpt
  │    → read-only Bearer key → Supabase短期要求箱
  │    ← Macから60秒間隔の外向きpoll → allowlist配下を読取 → 抜粋を返す
  ├─ 確認: get_review_status（保存まで済んだか。submit と同じ鍵で /api/obsidian-review/mcp へ）
  └─ 書込: submit_daily_review（今日の分）/ submit_historical_daily_review（過去の日付）。確定指示の後だけ
       → submit Bearer key → obsidian_review_inbox（一時キュー）
       ← Mac poll → Documents Vaultへno-clobber保存
       → 既存OGD helper → Google Drive同期 → ack後にCloud本文消去

Mac poll heartbeat → Supabase状態
Google Apps Script（5分trigger）→ 認証付きDashboard監視API
  → stale/recovery状態遷移時だけSlack #opsへ通知
```

Vault正本は `~/Documents/500_Obsidian_r1`。Google DriveはOGD同期ハブ、iPhoneはその同期先。ChatGPT/DashboardからGoogle Driveを直接編集しない。

## ChatGPTからの読み取り

### 権限・範囲

- 新しいread-only MCP: `/api/obsidian-vault/mcp`。認証鍵は `OBSIDIAN_REVIEW_READ_KEY`。
- Mac poll/response鍵は `OBSIDIAN_VAULT_POLL_KEY`。保存submit鍵 `OBSIDIAN_REVIEW_SUBMIT_KEY`、レビューpoll鍵 `OBSIDIAN_REVIEW_POLL_KEY`、監視鍵 `OBSIDIAN_REVIEW_MONITOR_KEY` と用途を分ける。
- 初期の固定allowlist:
  - `01_Journaling/★Journal/`
  - `04_Permanent Note/`
- クライアントが任意パスや他フォルダを指定できない。symlink、hidden path、Vault外参照、非Markdownを拒否する。
- テーマ検索はMacでMarkdownを走査し、上位最大10件・最大2抜粋/ノート・短いsnippetだけ返す。単一日・7日・30日範囲も指定できる。検索語なしの日付検索も可能。走査は最大12,000ファイル・64MB/要求に制限する。
- 詳細取得は過去検索で返した相対パスを使う。見出し指定があれば該当セクション、無ければノート全体を返す。1回は最大8,000文字で、超える時は `truncated: true`・`total_chars`・`next_offset` を返し、`offset` に `next_offset` を渡すと続きが読める。日次レビューの「生ログ」「戦術レビュー」は、本文の中に同じ高さの見出しがあっても最後まで返す（2026-12-31 修正。以前は見出しの1行だけになることがあった）。
- 返却結果に相対パス・日付・見出し・取得時刻を含める。全文Vaultのアップロードや意味検索indexは作らない。
- Queue request/resultは15分で失効し、Mac poll時または次の新規read request時に期限切れを掃除する。QueueのDBはRLS有効でservice_roleだけがアクセスする。
- 検索語と抜粋は応答中にSupabaseを通る。保存時以外の一時データであり、ログには本文・検索語・鍵を出さない。

### ChatGPT tool flow

1. `search_vault_notes` に検索語、または日付範囲（`from_date`/`to_date`、`days=7|30`）を渡す。
2. ツールから `request_id` が返ったら `get_vault_read_result` で結果を確認する。`pending` なら5秒程度後に再度確認する。Macが停止中なら完了と報告せず、応答待ち／期限切れと伝える。
3. 必要な原文箇所だけ `get_vault_note_excerpt` で取得する。結果のsource_pathを使い、出典を会話に付ける。

日次レビュー送信は既存の**別**tool `submit_daily_review` を維持する。ユーザーの「今日のレビューを確定」後だけ送る。受付応答は保存完了ではないので、同じ `review_id` で `get_review_status` を呼び、返った `line` をそのまま伝える。

過去の日付は `submit_historical_daily_review` を使う（今日や未来の日付には使わない）。対象の日付と内容を本人が確定した時だけ、1日1件ずつ送る。会話の要約を、確定した日記の代わりに送らない。

## Mac worker・保存安全性

- 既存worker `scripts/jarvis_obsidian_review_inbox.py` がレビュー保存とVault read requestの両方を処理する。既存と同じ60秒間隔で登録する（30日あたり約43,200回の外向きpoll）。
- 読取ロジックは `scripts/jarvis_obsidian_vault_reader.py`。Vault正本から直接read-only取得し、結果を一時queueへ返す。検索語やノート本文をMacログに出さない。
- レビュー保存は固定フォルダ `01_Journaling/★Journal/日次レビュー/`。既存ファイルに異なる本文があれば上書きしない。保存・OGD helper成功後だけackする。
- Google Drive APIのupload/patchは既存 `scripts/jarvis_obsidian_ogd_retag.py` 内でMacから実行する。Cloud APIにDrive tokenやDrive書込処理を持たせない。
- dry-runはCloud queueをclaimせず、Vault write・OGD同期・期限切れ削除をしない。

## Mac offlineのSlack通知

- Dashboardはreview/read pollの成功時刻を `obsidian_review_agent_status` に記録する。
- Apps Scriptは5分ごとに `/api/obsidian-review/monitor` を呼ぶ。最後のMac pollから5分を超えるとoffline、再度応答があればrecoveredと判定。
- monitorの呼出しは30日あたり約8,640回。
- 最初の監視呼出しから10分は起動猶予。Apps Scriptの実行遅延もあるため、通知目安はMac最終応答から約5〜10分＋GAS遅延。
- Slack `#ops` には状態遷移時のみ短い通知を送る。成功状態の定期投稿なし。同じ状態で通知を繰り返さない。
- Slack webhookはVercel環境変数 `SLACK_WEBHOOK_AI_TEAM_OPS` に置き、GASにはmonitor endpoint/keyだけを置く。
- Apps Script source: `apps-script/obsidian-review-watchdog/`。

## 実運用の記録

- 2026-11-10分: Macログに `saved and synced`、Vault内に生ログ・戦術レビューの2ファイルを確認済み。OGD helperとackまで成功。iPhone画面での表示は未確認。
- 2026-11-12分: 前回の読み取りdry-runでpendingなし、Vault内保存なし。依頼時点の「送信保留」と整合。ChatGPT側の送信履歴は確認していない。
- 2026-11-12: Supabase migration適用、Vercel Productionにread/poll/monitor鍵とSlack webhookを設定、既存owner-only Site pluginへ読み取りツールを追加して公開済み。PR #379をmainへmerge済み。
- 残作業: Mac LaunchAgentの一時worktree参照を安定worktreeへ付け替え、Google Apps ScriptのScript Properties/5分triggerを登録する。Apps Script画面操作とlive検索による動作確認は未完了。

## 有効化に必要な作業

1. 完了: PR #379をmerge/deployし、Supabase migrationを適用した。
2. 完了: Vercel Productionへ以下を秘密変数として設定した（値はGit・チャットへ書かない）。
   - `OBSIDIAN_REVIEW_READ_KEY`
   - `OBSIDIAN_VAULT_POLL_KEY`
   - `OBSIDIAN_REVIEW_MONITOR_KEY`
   - `SLACK_WEBHOOK_AI_TEAM_OPS`（既存設定が使える場合は再設定不要）
3. 完了: Macの `~/git-repos/.env.jarvis_private` に `OBSIDIAN_VAULT_POLL_KEY` を追加した。
4. 次: 安定したcheckoutから `launchd/install_obsidian_review_inbox_launchd.sh` を実行し、一時worktree参照を付け替える。
5. 次: `apps-script/obsidian-review-watchdog/README.md` に従いGAS private projectを作り、Script Propertiesを設定してtriggerを登録する。
6. 完了: 既存owner-only ChatGPT Site plugin「Obsidian 日次レビュー」を読み取り3 toolを含むversion 3に更新。必要なら新しいChatGPT会話を開いてtool一覧を更新する（今の版は下の「Site plugin の今の版と直し方」）。
7. 設定後、許可範囲内の一件で出典付き検索→抜粋取得、offline/recoveryの通知を確認する。失敗時に成功扱いしない。

## 既知の制約

- Markdown全文を対象に毎回走査する初期実装。上限12,000 Markdown files・64MB/要求・2MB/ファイル。速度を実測し、遅くなった場合に限りSQLite FTS5を検討する。
- GSuite/GAS time triggerはbest-effortで、5分きっかりを保証しない。さらに早い通知が必要なら安定した外部monitorを別途選ぶ。
- Slack通知失敗時はstateを更新しないため次回monitorで再試行する。Slack成功後にDB更新だけ失敗したときは通知が重複する可能性がある。
- Mac offline時のread要求は15分で失効。検索結果の全文は返さず、固定サイズの抜粋だけ返す。
- ChatGPT toolから取得可能なのは現在の会話でユーザーが指定したログ／過去Vaultの許可範囲だけ。非表示のChatGPT会話履歴を自動取得する機能ではない。

## 関連実装

- API: `apps/jarvis-dashboard/app/api/obsidian-review/{submit,mcp,inbox,monitor}/`
- 読取API: `apps/jarvis-dashboard/app/api/obsidian-vault/{mcp,inbox}/`
- DB: `apps/jarvis-dashboard/supabase/migrations/20261110_obsidian_review_inbox.sql`, `20261112_obsidian_vault_read_watchdog.sql`
- Mac: `scripts/jarvis_obsidian_review_inbox.py`, `scripts/jarvis_obsidian_vault_reader.py`
- Watchdog: `apps-script/obsidian-review-watchdog/`
- submit schema: `docs/obsidian-review-submit-openapi.yaml`

## 障害時の検索のみ復旧（2026-11-20）

- `jarvis_obsidian_review_inbox.py --reads-only` は検索・抜粋要求だけを処理する。レビューはCloudに保留し、Vault保存も保存完了ackも行わない。`--dry-run` とは異なり検索結果は返す。
- `launchd/install_obsidian_review_inbox_launchd.sh --reads-only` でこのモードを60秒間隔のLaunchAgentへ永続設定できる。保留レビューの確認が済むまで、この引数を外して再登録しない。
- poll API自体の既存の期限切れ掃除・heartbeat更新・検索要求claimは動く。`--reads-only` は通信・DBを一切変更しない調査モードではない。
- Mac実行用コピーは `~/.local/libexec/jarvis-obsidian-review/`（`scripts/` と `launchd/` の構造を保持）。Git worktreeとは分離する。認証情報はコピーせず既存 `~/git-repos/.env.jarvis_private` を使う。
- 配置対象はworker、Vault reader、runner、installerの4ファイル。変更時はテスト済み版を配置し、ハッシュを照合する。実行フォルダを整理・削除するときは先にLaunchAgentの参照を確認する。
- 復旧前にplistをバックアップ。`launchctl print gui/$(id -u)/com.matsunoma.jarvis.obsidian-review-inbox` の起動先・引数・終了コードと、`~/Library/Logs/jarvis_obsidian_review/inbox_*.log` を確認する。
- 検証はChatGPTから新規検索→次の定時pollログで処理ID確認→同じIDで結果取得→必要なら抜粋取得。起動直後は `not running` でも正常（定時実行型）。終了コード0とheartbeat、実際の結果返却で判定する。
- 監視DBの `offline` はMac本体の電源・スリープを断定するものではなく、poll停止を意味する。Cloudの受信成功、Macの保存成功、Drive/iPhone同期完了はそれぞれ分けて報告する。


## 2026-11-13 月別日付ノート保存（現行仕様）

- 新規保存先は `01_Journaling/★Journal/YYYY-MM/YYYY-MM-DD.md`。例: `2026-11/2026-11-12.md`、翌月は `2026-12/2026-12-01.md`。実行日ではなくレビュー対象日で決定し、月フォルダがなければ作成する。
- 1ノート内に「生ログ」「戦術レビュー」を格納。本文の末尾空白も保持する。既存の同一内容なら再利用し、異なる内容なら上書きせずエラー。同一日の別レビューも自動追記しない。
- Mac workerはDrive upload helperを呼ばない。既存Obsidianプラグインによる同期に任せ、同期設定は変えない。Obsidianが終了中の場合など、Drive/iPhone反映を保存完了と同時に保証しない。
- APIの内部 `delivered` はローカル保存receiptを意味する。Google DriveやiPhoneへの反映確認とは分離する。旧2ファイル形式のreceiptは更新中の互換性のため受理する。
- 11月12日分は旧2ファイルから本文を読み、新規日付ノートを作成する。既存2ファイルは削除せず保持する。Cloud本文は既に消去済みなので、元の送信本文とのバイト一致を遡って保証するものではない。
- review_idによるChatGPTの保存状態照会tool追加は別途未実装。既存ログの古い `saved and synced` は現在のworkerでは `saved locally` として区別する。

## 2026-11-30 保存再開・iPhone 経路の修正（現行）

- 11/20〜11/29 は LaunchAgent が `--reads-only` のままで、11/19・11/24・11/26 が Cloud に pending のまま残っていた。11/29 23:39 に保存モードへ戻し、11/24・11/26 を保存・ack した（本文の文字数が受付時と一致）
- **iPhone 経路の訂正**: 11/12〜11/16 の月別ノートは Drive for desktop の「マイ Mac/Documents」バックアップに入っていただけで、OGD プラグインの Drive ツリー（drive.file スコープ）には無かった。iPhone の Pull で見えなかったのはこのため。Mac の Obsidian はほぼ起動しないので、プラグインの自動 push には頼れない
- 現在の worker は保存後（と15分ごとの再試行）に、OGD 管理表 `driveIdToPath` に無い月別ノート `★Journal/YYYY-MM/YYYY-MM-DD*.md` を既存 `scripts/jarvis_obsidian_ogd_retag.py` で OGD トークン経由・vault/path プロパティ付きで上げる。失敗しても保存と ack は止めない（ログに `OGD upload failed`）。止める: `--no-ogd-push`
- `--hold-date YYYY-MM-DD`（複数可）: その日付のレビューだけ Cloud に pending のまま残す。`--allow-second-note-date YYYY-MM-DD`: 本人判断がある日付に限り、同日の別内容を `YYYY-MM-DD_2.md` に保存する（普段は従来どおり上書きせずエラー）。11/19 は松野さん判断で両方保存（先の版=`2026-11-19.md`、後の版=`2026-11-19_2.md`）
- 監視: 5分監視が、pending が2時間以上 Mac に保存されないとき #ops に1行（新しく滞留した review_id ごとに1回。`obsidian_review_agent_status.pending_alert_ids`）
- ログ: runner の14日超ログ削除が `exit` の後ろにあって動いていなかったのを修正
- インストール: `zsh ~/.local/libexec/jarvis-obsidian-review/launchd/install_obsidian_review_inbox_launchd.sh [--reads-only] [--hold-date YYYY-MM-DD]... [--no-ogd-push]`。実行コピーの配置対象は worker・Vault reader・**OGD retag**・runner・installer の5ファイル
- ChatGPT から review_id で保存状態を照会する道具は作らない（後で）→ 2026-12-31 に実装（下の「保存確認の1行」）。日常の確認は「iPhone で Pull → 出てこなければ Slack #ops を見る」

### 日常の確認

1. ChatGPT で「確定」→ 受付（review_id）
2. 2分ほど後に iPhone の Obsidian で「Pull from Google Drive」→ `★Journal/YYYY-MM/YYYY-MM-DD.md` を開く
3. 出てこなければ Slack #ops（Mac停止・2時間超の滞留を通知）を見て、Miss Lemon に「レビュー保存を確認して」と言う

### テストと iPhone の Pull（2026-11-30 追記）

- `submit_daily_review` は日付を引数で受ける（サーバで今日に固定しない）。11/30 の音声テストでは「2099-12-30」と頼んでも ChatGPT が今日の日付で送り、本番の `2026-11-30.md` に入った（Vault の外の `~/.jarvis_reports/obsidian_test_quarantine/` へ移し、OGD Drive はゴミ箱へ）。音声チャットモードから保存ツールが動くことは確認できた
- 保存経路のテストは Miss Lemon が submit API で 2099-12-31 を使って行う。ChatGPT から試すときは文字のチャットで、確認カードの `date` を見てから許可する。本番の日付に入ったら隔離する
- iPhone の OGD プラグイン（v3.1.1）では、丸い矢印のリボンアイコンは **Push**。Pull はコマンドパレットの「Pull from Google Drive」だけ。起動時に自動で Pull が走り、その最中は Pull/Push を押しても通知なしで何もしない

## 2026-12-31 保存確認の1行（アイテム790・D3）

「受け付けた」と「保存された」を分けて、毎回1行で確かめられるようにする。

| 段 | 何を確かめるか | 残す列（`obsidian_review_inbox`） |
|---|---|---|
| 受付 | 文字数と `sha256(生ログ + NUL + 戦術レビュー)`（本文は今までどおり保存後に消す） | `content_sha256` `raw_chars` `tactical_chars` |
| Mac 保存 | 書いたノートを読み戻し、ハッシュが受付と同じか。違えば 409 で本文を Cloud に残す | `readback_ok` `readback_at` |
| Drive | iPhone が Pull する Drive の写しと md5 が同じか（60秒ごとに確かめ、同じになったら `ok`） | `drive_status` `drive_checked_at` |
| 保存できない | 理由の短い符号だけ（本文は入れない）。例 `different_note_exists` | `save_error` |

- ChatGPT の道具 `get_review_status`（`/api/obsidian-review/mcp`）: `review_id` を渡すと `state`・`line`・`retry_after_seconds` を返す。2分たっても Mac に保存されていなければ「まだ保存されていません」。本文は返さない
- 同じ `review_id` で日付か中身が違う送信は、黙って重複扱いにせず断る（submit API は 409）。同じ中身の再送は今までどおり重複として受ける
- Mac に保存してから1時間たっても Drive に無い時は、5分監視が #ops に1行（1件につき1回・`drive_alerted_at`）
- 入れる順番: ①migration `20270105_obsidian_review_receipt.sql` を適用 → ②マージ（Vercel へ反映）→ ③Mac の実行用コピーの worker を入れ替えてハッシュを照合 → ④ChatGPT の Site plugin に `get_review_status` を足す。**①より先に②をすると受付が失敗する**
- ②と③の間に保存された分は「読み戻しの照合は済んでいません」と出る（古い worker は読み戻しの値を送らないため）
- 戻す時: コードを戻してから `supabase/rollback/20270105_obsidian_review_receipt_drop.sql`

## 2026-12-31 「書いたのに届かない」を調べる手がかり（アイテム790）

12/23〜12/30 の日記が1件も届いていなかった。Supabase の API ログ（約7日残る）では、12/24 13:28 以降に受付の表への書き込みの試みが0件で、受付より手前で止まっていた。入口で断った送信は跡が残らず、断られたのか送られていないのかを後から分けられなかった。

- 入口（MCP・submit API）で断った時は、`obsidian_review_rejected {"via","reason"}` を Vercel のログに残す。reason は `key_missing`・`key_mismatch`・本文の検査の結果・`review_id_conflict` など。本文・鍵・番号は書かない
- 調べる順番: ①Vercel の runtime errors（7日分）に `obsidian_review_rejected` があるか → ②Supabase の `edge_logs` に `/rest/v1/obsidian_review_inbox` への POST があるか → ③どちらも無ければ、ChatGPT から送られていない（道具が呼ばれていない・プラグインが外れている）
- 続けて届かない日数が3日になった朝に「記録の健康」が知らせる
- 読み戻しの限界: 生ログの本文の中に `## 戦術レビュー` と同じ見出しがあると、見出しを指定した読み戻しはそこで区切る（保存したノートは欠けない。見出しを付けずに読めば全部返る）

## Site plugin の今の版と直し方（2026-12-31・アイテム790）

ChatGPT の Site「Obsidian日次レビュー」（本人だけ）は**バージョン5**。道具は6つ。

| 道具 | 種類 | 使う時 |
|---|---|---|
| `submit_daily_review` | 書く | 今日の日次レビューを確定した時 |
| `submit_historical_daily_review` | 書く | 本人が日付と内容を確定した過去の1日分 |
| `get_review_status` | 読む | 送った後に、保存まで済んだかを確かめる（バージョン5で追加） |
| `search_vault_notes` | 読む | 過去のノートを探す |
| `get_vault_read_result` | 読む | 検索の結果を受け取る |
| `get_vault_note_excerpt` | 読む | ノートや見出しの中身を読む |

- 道具の名前・説明・引数は Site 自身のコード（`app/mcp/route.ts`・このリポの外）が持つ。Dashboard の MCP を直しても、ChatGPT には自動では入らない
- 直す順番: ①ChatGPT の Space →「サイト」→「Obsidian日次レビュー」の編集画面で、直す点を頼む（先に差分だけ見て、確かめてから公開） → ②設定 → プラグイン → Obsidian日次レビュー →「ツールを更新」 → ③プラグインの詳細の「アプリ」で道具の一覧を見る
- ①だけ、②だけでは入らない。公開の前に「ツールを更新」を押しても、道具は5つのままだった
- 直しの確認で書く道具2つを呼ばない（本番の日記に入る）。読むだけの `get_review_status` を、保存済みの `review_id` で呼ぶ
- 確かめた事: バージョン5で、新しいチャットから `get_review_status` を1回呼び、Dashboard の API と同じ1行が返った。`submit_daily_review` の後に自分から呼ぶかは、次に日記を確定した時に見る

## 2026-12-31 同じ日のノートは両方残す・日付ノートは月フォルダへ（アイテム837・現行）

松野さんの決定（12/31）。上の「異なる内容なら上書きせずエラー」「`--allow-second-note-date`」はこれに置き換わる（オプションは廃止）。

- **書き先は1つ**: 日付ノートは `★Journal/YYYY-MM/YYYY-MM-DD.md`。iPhone・Mac のデイリーノートも日付の形を `YYYY-MM/YYYY-MM-DD` にする
- **同じ日に別の中身がある時**は `YYYY-MM-DD_2.md`（_3 …）に並べる。上書き・結合はしない。同じ review_id のノートが保存後に書き換わっていた時だけは、写しを増やさずエラー（`different_note_exists`）
- **iPhone が先の日**: worker は保存の前に、その日のノートだけ `ogd_pull` で Mac に取り込む。Drive を確かめられない時は保存を待つ（`drive_check_failed`・次の1分で再試行・2時間で #ops）。上げる時は `ogd_retag --create-only` で、Drive にある別の中身を上書きしない（`conflict`・終了コード 3）
- **ChatGPT が先の日**: iPhone が Pull せずに同じ日のノートを作って Push すると、Drive のレビューは iPhone の中身に置き換わる（プラグインの動き）。Mac に残っているレビューは、次の `ogd_pull` が `_2` へよけてから取り込み、worker がそれを Drive へ上げる
- 読む側: Quiet Edge とグルコンは同じ日の長い方を使う。家族週報・アドバイザー週次は `_2` 以降も読み、同じ日の分をまとめる
- 週次の点検（314）が、月フォルダの外の日付ノートを数え、1件以上なら1行出す。寄せる道具は `scripts/jarvis_obsidian_journal_move.py`（控え → 移動表 → 照合 → 移す → 照合。Drive の古い写しは完全に消す。残すと `ogd_pull` が元の場所に作り直す）
- 実行コピーの配置対象は **OGD pull** を足して6ファイル。pull が無いと保存を待ち続けるので、worker と一緒に置く
- 順番: 実行コピーを新しくしてから、iPhone のデイリーノートの設定を変える（先に変えると、古い worker が iPhone のノートを Drive で上書きしうる）
