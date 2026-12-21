# 送信前品質係

**作業を始めたら、まず [`PROGRESS.md`](./PROGRESS.md) を読む。**

ID: **311**（旧フォルダ `10_` → 3桁化）。  
外に出る文面を、**送信前に機械的に止めるゲート**。文面の良し悪しは見ない。抜け・誤送を止めるだけ。送信ボタンは押さない。

### 実行の正（2026-10-18）

- FlowForgeの「AIエージェント」＝役割ラベル。点検本体は **ルールエンジン（Python）**（LLM従量は初版不要）
- 報告は既存 `jarvis_slack_webhook_post.py`（`.env.jarvis_private` の Webhook）
- **本線CLI**: `~/git-repos/scripts/jarvis_send_gate_311.py`
  - 経路B: `--draft` `--source` `--dry-run` / `--post`
  - 経路A: `--from-inbox`（`input/*.md` → `processed/`。`README`/`example_*` スキップ）
  - 上流キック: `--enqueue --draft … --source …`
- **定常**: launchd `com.matsunoma.jarvis.send-gate-311-inbox-poll`（15分）  
  設置: `launchd/install_send_gate_311_inbox_poll_launchd.sh`  
  無効: `JARVIS_SEND_GATE_311_POLL_DISABLE=1` または uninstall
- **上流**: 211＝apply後自動enqueue／ホーク＝`action: send_gate_311`（bucho poll）／手順 `docs/phase3-upstream.md`
- 禁止パターン: `config/banned_patterns.yaml`
- Phase 1〜3 済
- NG／要確認の報告は「要約・内訳・見方・次」を必ず含める（運用しながら文言を磨く）
- **判定は3状態**（2026-11-21）: OK＝全点検が確認済み／**要確認**＝NGではないが確認できていない項目あり（「照合スキップ」「紐づけのみ」「To空欄」「送信経路不明」）。送信者は From 明記なら本人名義か検査、From 無しでも **source が本人名義の確かな経路**（yoritoori_send＝個人Gmailトークンのみ／kurashift＝本人の estate・admin トークン）なら ok、経路不明は要確認。**物件問合せ（source=kurashift_inquiry）の宛先**は物件進行ゲートで本人が Yes を押してから送るため、照合なし・紐づけのみでも ok（理由「物件ゲートで本人承認済み」。禁止宛先・From本人外は ng のまま／2026-11-21 松野さん判断）／NG＝明らかな問題。exit code: OK=0・NG=10・要確認=11。**要確認は送信許可ではない**（0以外は上流が送らない）
- **重複防止**（2026-11-21）: 経路A（`--post`）は依頼ID（ファイル名の時刻＋source）と内容ハッシュ（draft_path＋下書き本文）を `.jarvis_state/send_gate_311_seen.json` に記録。判定済みは「重複スキップ」でログのみ→processed/ へ。再判定は `--force-recheck`（履歴に残る）

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/311](https://jarvis-dashboard-amber.vercel.app/agent-team/311)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_jTD-Wasy2tAaUlkDk_1EFdTk](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_jTD-Wasy2tAaUlkDk_1EFdTk)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge 改訂版（移行期間の参考・読むだけ）**: [flow_jTD-Wasy2tAaUlkDk_1EFdTk](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_jTD-Wasy2tAaUlkDk_1EFdTk)（きっかけ起動）
- **FlowForge 変更前（デモ・触らない）**: [flow_AKQv6lgUEtudWlE5fQUhQnh2](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_AKQv6lgUEtudWlE5fQUhQnh2)
- 一覧・進捗: [`15_FlowForge全体系_進捗_20261010.md`](../../15_FlowForge全体系_進捗_20261010.md)
- 設計メモ: [`flow.md`](./flow.md)／人向け1枚: [`README.md`](./README.md)

## 1. 役割

- やること:
  - 渡された **下書き1件** について、初版チェック3点を実施
  - 結果は **OK／要確認／NG** と理由1行
  - NG・要確認 → Slack `#consult`（送信を止める材料。見出しで区別）／OK は Slack に投稿しない（`output/` のログのみ・2026-12-11）
- やらないこと:
  - 日次で「何が下書きに入ったか」のデルタ探索
  - 文面の書き換え・誤字校正・トーン修正（**それは Jarvis の送信プレビュー点検**＝`jarvis-outbound-confirm`。311ではない）
  - 了承なしの本番送信
  - 秘密の再掲

### 初版チェック（3点＋宛名整合）

1. **宛先** — アドレス／フォームURLが対象の会社・スレッドと一致。返信なら元スレッド相手と同じか
2. **本人名** — 送信者が松野真治、返信先が `matsuno.estate@gmail.com`。相手担当者名の食い違い
3. **運営宛禁止** — ポータル運営・サイト管理者・noreply 等になっていないか
4. **本文宛名 ↔ 実To**（送信直前・`--resolved-to` または `--yoritoori-partner` があるとき）— 例: 本文「清水様」なのに Reply-All で To=和久のみ → **NG**（`greet_email_hints`）

物件名照合は2版以降（KURASHIFT deals の識別が埋まってから）。

### Jarvis 会話送信との接続（2026-10-18）

松野が「送ってOK」と言ったあと、Jarvis は **送信実行の直前に本ゲート**を走らせる（`jarvis-outbound-confirm.mdc`）。  
OK→送信／NG→送らず再確認。311自体は送信ボタンを押さない。

### 物件第一問合せ（KURASHIFT・2026-10-22）

- 上流: Slack 物件進行ゲート **Yes** 後の `re_deal_inquiry_send`（Mac worker）
- `jarvis_kurashift_re_inquiry.py` が送信直前に `source=kurashift_inquiry` で本ゲートを実行
- NG → 送らない・job 失敗相当・`#consult` 通知。二重送信ロック（job claim）は 311 の外
- 無効化: `JARVIS_INQUIRY_311_DISABLE=1`
- Vercel 冗長送信は 311-lite（self／運営宛のみ）。フルゲートは Mac 本線

## 2. 動き出す合図

- [ ] 人が頼む（副・手動のみ。本線ではない）
- [ ] 時間（**使わない**。旧デモの毎日18:00は捨てた）
- [x] **何かが届いたら／きっかけ** — 上流が下書きパスを渡したとき → **人間ノードを挟まず AI が点検**  
  対象上流: **S9**（管理会社開拓）／**211**（返信案内下書き）／**ホーク**（業者返信等）／S2 送信前／**物件進行ゲート Yes（kurashift_inquiry）**

### パス受領の二本柱（確定 2026-10-17）

| 経路 | 誰向け | やり方 |
|---|---|---|
| **A. inbox MD** | S9／ホーク | `input/`（または Drive 相当）に短い依頼 MD（`draft_path` / `source`）。Jarvis／poll が拾う（311 の取込口＝仕組みとして維持。日常の依頼キューではない。依頼は #ai-hub の案件スレッド・78_） |
| **B. CLI** | 211 GHA・Jarvis | `jarvis_send_gate_311.py --draft … --source …`（実装時） |

ペイロード最小: `draft_path`＋`source`（s9|211|hawk|s2|manual）。本文は渡さない。  
**フロー上の「人間が見る」は入れない**（パス確認も判定レビューも）。人が見るのは送信直前の outbound-confirm のみ。結果は Slack。

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| チャット・検索 | ○ | 渡された下書き・やり取り.md を読む |
| 外部連携（API/MCP） | △ | 必要なら読取のみ（送信しない） |
| CLI | ○ | パス受領 B・点検本体 |
| ブラウザ | △ | 最終画面の目視補助まで |
| 画面操作 | × | 送信クリックは人 |

**人が確かめる**: 外に出す（送信・投稿）。金・削除も人。ゲート途中の承認待ちは置かない。

## 4. 報告先

| 種別 | 行き先 |
|---|---|
| 通過（OK） | 投稿しない（`output/` のログのみ） |
| NG・要確認・要判断 | Slack `#consult` |
| Webhook | `SLACK_WEBHOOK_AI_TEAM_CONSULT`（URLは env のみ） |

### Slack 書き出し（FRIDAY／Jarvis 共通）

| ch | いつ |
|---|---|
| `#report` | 完了・定型・生存確認 |
| `#consult` | 要判断。末尾「次の担当」3行必須 |
| `#ops` | 障害・失敗・枠切れ |

`#consult` 末尾: `次: Grokで続行 | Jarvisに依頼 | 人判断のみ` ＋ `担当メモ` ＋ `橋渡し`  
正本: [`38_Slack書き出し_FRIDAY_Jarvis_20261018.md`](../../38_Slack書き出し_FRIDAY_Jarvis_20261018.md) · [`36_`](../../36_Slack_consult手渡し_次の担当_20261018.md)

受け渡しの正本は [`78_受け渡し体制`](../../78_受け渡し体制_20261222.md)（2026-12-22）。窓口は大佐（不在時は番頭さん）。依頼・進捗は #ai-hub の同じ案件スレッドで案件ID・担当・次の手をそろえる。状態は既存Supabase表、添付・長文はDrive。上の「Jarvisに依頼」は「大佐（不在時は番頭さん）へ」と読む（形式自体は変えない）。

## 5. 成果物の置き場

- 下書き正本: OneDrive 各パートナー `4.送信下書き.txt` 等（**きっかけで渡されたパスのみ**）
- **Drive／OneDrive の下書きが launchd から読めない（`[Errno 11] Resource deadlock avoided`）**: launchd 起動のプロセスは未ダウンロードファイルの取得が OFF で始まる。`scripts/jarvis_cloud_file.py` を import すると ON になる（2026-11-14 修正。10/24〜11/14 にハウ住む緑店の下書きで止まっていた原因）。Drive の新しい読み込みは必ず `jarvis_cloud_file` 経由で
- ルール: `jarvis-outbound-confirm.mdc` / `partner-email-send.mdc`
- ログ: このフォルダ `logs/`

## 6. 作業手順（チェックリスト）

1. A または B で `draft_path` を受け取り、更新日時を確認（1件）
2. 3点点検（自動・人間待ちなし）
3. OK／要確認／NG＋理由1行を出す（書き換え・送信はしない）
4. NG・要確認 → `#consult`／OK → 投稿なし
5. ユーザー了承後の送信は別タスク（outbound-confirm）

## 7. 改善ログ

| 日付 | 変更 |
|---|---|
| 2026-10-09 | ハブ初期化・候補として作成 |
| 2026-10-09 | 3桁化（旧10_ → 311）。ビルダー部門「品質・タスク運用管理室」配下へ |
| 2026-10-16 | ホーク修正指示: 次作る＝311。3点ゲート・人が頼む→上流送信前 |
| 2026-10-17 | 改訂版 FlowForge `flow_x4Sw8…`（きっかけ）。18時定期は捨て。変更前デモ `flow_AKQv6…` は残置 |
| 2026-10-17 | 開始＝A+B確定。人間ノード削除。結果系＝Slack #report／#consult |
| 2026-10-17 | FlowForge に経路A／B分岐＋合流（次の担当=AI）を明示 |
| 2026-10-18 | Phase1 CLI＋Slack。Phase2 inbox poll（15分 launchd） |
| 2026-10-18 | Phase3 上流キック（enqueue・211配線・ホーク action） |
| 2026-10-18 | 本文宛名↔実To（yoritoori dry-run）。Jarvis「了承後→311→送信」ルール接続 |
| 2026-11-21 | P0: 3状態判定（OK／要確認／NG）・依頼の重複排除（state＋`--force-recheck`）・非公開 restore が処理済み依頼を input/ へ戻さない（同名が processed/ にあれば戻さない）。11/19 の1依頼が30分ごとに82回再判定された事故の再発防止 |

## 人に渡す時に変える所

書き方の手本: [`docs/人に渡せる作り_書き方の手本_20261212.md`](../../../人に渡せる作り_書き方の手本_20261212.md)。値はここに書かない（本物は `.env.jarvis_private`。変数の名前は [`config/personal.example.env`](../../../../config/personal.example.env)）。

- 変数 `SEND_GATE_ALLOWED_FROM_EMAILS` … 差出人として許す自分のアドレス（カンマ区切り）。`config/banned_patterns.yaml` の `allowed_from_emails` に足される
- 変数 `SEND_GATE_GREET_EMAIL_HINTS_JSON` … 本文の「〇〇様」とメールの対応（`{"呼び": "メール"}` の JSON）。`greet_email_hints` に足される
- 変数 `SEND_GATE_CONTACT_LIST_PATH` … パートナー連絡先一覧（YAML）の置き場（任意。無ければホームの OneDrive 配下の標準の置き場）
- 変数 `PERSONAL_EMAIL`・`COMPANY_EMAIL` … 本人名義として許す From（`allowed_from_env_keys` が名前を指す）
- `config/banned_patterns.yaml` の禁止語・宛先の型 … 相手の取引先に合わせて足し引き（個人の値は書かず、上の変数へ）
- 未確認: 相手の連絡先一覧の列の形

## 入れる物の一覧

- Python 3.11 と `pyyaml`
- パートナー連絡先一覧（YAML）と、やり取りのフォルダ（OneDrive 同期）
- 下書きの置き場 `input/`（このフォルダ。無ければ作る）
- 動作確認: `python3 scripts/jarvis_send_gate_311.py --help`

## 2026-12-20 判定ずれの修正

Slack の判定行は OK=🟢・要確認=🟡・NG=🔴。要確認の exit=11 と送信停止は従来どおり。
