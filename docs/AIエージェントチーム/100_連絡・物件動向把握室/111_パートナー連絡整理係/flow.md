# フロー — パートナー連絡整理係（定時レポート改訂）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/111](https://jarvis-dashboard-amber.vercel.app/agent-team/111)と、このフォルダの [`flow.json`](./flow.json)
- FlowForge は移行期間の参考・読むだけ: [flow_AZNxdNkT5-DNZyL5pK4AMrbj](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_AZNxdNkT5-DNZyL5pK4AMrbj)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- FlowForge: https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_AZNxdNkT5-DNZyL5pK4AMrbj
- （旧版・線が分岐したまま）: `flow_TDZ4csQg3-8uaOCiIP4vyGrM`
- Flowforge 入口: https://flowforge-259747770348.asia-northeast1.run.app/
- 更新: 2026-10-10（一本合流・Notion削除。昼11:50 GHA／夜20:30 Mac＋ダッシュボード）

## いまの結論（文字1行）

開始（昼／夜／副合図）→ **枠ごとに取込**（昼=Gmail+CW／夜=Dashboard+LINE）→ **同じ**「更新時のみ Slack `#report`」に**合流** → 人は MD／Gmail で対処。Notionログは使わない。815はダッシュボード別枠。

## 合流の考え方

昼と夜はトリガー・取込手段が違うが、**並行の別フローではなく分岐→合流**。外部ツール（GHA／launchd）は「取込」ノードの実装手段であり、AI要約や Slack 報告と線が切れない。最終出口は常に `#report`（更新ゼロなら送らない）。

## チャネル色分け

| 色 | チャネル | 昼 | 夜 |
|---|---|---|---|
| パートナー本線 | Gmail / Chatwork / LINEグループ | GHA（Gmail/CW） | Macフル（LINE中心） |
| 補完 | iMessage / MailGates / くらさぽ | なし | Macフル |
| 情報収集（別枠） | 815オプチャ | 報告に載せない | Jarvis `/openchat` |

## ステップ一覧

| # | 内容 | 方法 | 人/AI | ツール例 |
|---|---|---|---|---|
| 1a | **昼トリガー** 11:50 JST（GHA） | 時間 | AI | GitHub Actions |
| 1b | **夜トリガー** 20:30 JST（launchd）／未実施なら Jarvis 会話でも可 | 時間＋起動 | AI | `com.matsunoma.jarvis.partner-111-night` |
| 1c | （副）合図「パートナー確認して」／「パートナーからのメールなどを確認して」 | 1 | AI | Cursor / Jarvis / Codex |
| 2 | 昼: Gmail＋Chatwork → `5.やり取り.md` | 2+3 | AI | `jarvis_gha_partner_*`（Graph） |
| 3 | 夜: ダッシュボードを開く | 2 | AI（表示）／人が見る | Jarvis dashboard |
| 4 | 夜: LINEグループ取込（Tcell/LEAF/823）。必要なら iMessage・MailGates | 2+3（QR時は人） | AI | CHRLINE／公式エクスポート／yoritoori |
| 5 | 件数集計。**更新ゼロなら Slack 送らない** | 3 | AI | state／集計 |
| 6 | Slack `#report`（枠=昼 or 夜・チャネル別件数・失敗・相談有無） | 1 | **人が確かめる** | Webhook `#report` |
| 7 | 松野がダッシュボード／Slack／必要なら `5.やり取り.md` で要否判断 | （人） | **人が確かめる** | |
| 8 | 送信は別係・了承後のみ | 2+3 | **人が確かめる** | `yoritoori_send` 等 |

**人が確かめる印**: 6＝報告材料／7＝読み直し／8＝送信。金・削除はこの係では原則やらない。  
**ウェイクワードの意味**: 「パートナーからのメールなどを確認して」は Gmail 単独ではなく、Gmail／Chatwork／LINE／メッセージ（必要時 iMessage・MailGates・くらさぽ）の最新化・横断確認。  
**やらない**: 昼に CHRLINE／オプチャ必須、夜に全社員フロー個別オープン、更新ゼロの「特になし」連投、**Notion へのワークログ記録**。  
**人が見る場所**: 詳細は `5.やり取り.md` のみで足りる。気づきは Slack `#report`（受動）＋ Gmail 要対応（能動）→ Jarvis に指示。→ [`運用メモ_人が見る場所.md`](./運用メモ_人が見る場所.md)

## LINE 本文の欠け → #ops に1行 → トーク履歴で補う（2026-12-11〜）

**どこに**: 夜枠（20:30）の LINE 取込の直後。**何を**: 本文が読めなかった件数と打ち切り件数を数えて `#ops` に1行。**どう使う**: 出たら iPhone でトーク履歴を送るだけ。

1. **数える**（プログラム）: `scripts/jarvis_line_body_gap_notice.py`。今夜の本文取得率の記録（読めなかった／見た件数）と、再照会の打ち切り（exhausted）をトーク種別（1対1・グループ）ごとに数える。設定は `config/line_body_gap_notice.yaml` の1か所。
2. **知らせる**（プログラム → Slack `#ops`）: 1件でもあれば1行。例: `【111 パートナー連絡整理・夜：LINE本文の欠け】🟡途中（本文読めず 1対1 3/4件／打ち切り 1対1 7件・グループ 5件）｜件:—｜次:…`。相手名・トーク名・本文は出さない。
   - 出さない晩: 欠け0件／前回通知と同じ欠け（7日ごとに1回だけ再通知）／通知後にそのトークの履歴を取り込んだ。
   - LINE 取込そのものが失敗・スキップした晩は `#report` の ⚠️ に任せ、ここでは出さない（二重にしない）。
   - 記録が読めない晩は「判定できない」とログに残し、0件とは扱わない。
3. **補う**（人 → プログラム）: 松野さんが iPhone で送る（下の手順）。15分おきの取込（`line_export_poll_runner.sh`）がメールから拾い、`5.やり取り.md` の欠けを直し、打ち切りで無い発言を足す。
4. **確かめる**: 夜ログ `~/Library/Logs/jarvis_partner_111_night/night_*.log` の `📎 LINE本文の欠け通知:` 行（出した／出さなかった＋理由）。取込は `~/Library/Logs/jarvis_line_export/poll_*.log` の「修復」「追記」。

### 松野さんの手順（iPhone・1分）

1. LINE で欠けが出たトークを開く
2. 右上 ≡ →「その他」→「トーク履歴を送信」
3. 「メール」→ 自分のアドレスへ送信

置き場: 自分宛メール（取込が自動で拾う）。メールが使えない時は、ファイルアプリで OneDrive の `000_共通/LINE公式エクスポート/inbox/` に保存してもよい。

### 仕組みの決まり（工兵向け）

- 振り分けは OneDrive の `000_共通/line_export_routes.yaml`（非公開）。1対1 は `group: false` の経路を足し、`append_since: YYYY-MM-DD` でそれより前の発言は足さない（書き出しは全履歴が入るため）。名前のヒントは公開リポに書かない。
- 欠けの修復は種別を分ける: グループの書き出しで 1対1 の欠けを埋めない（逆も）。
- 振り分け先が無い書き出しは `LINE公式エクスポート/failed/` に落ちる。経路を足してから取り込み直す（本番 MD への書き込みなので1件ごとに確認）。
