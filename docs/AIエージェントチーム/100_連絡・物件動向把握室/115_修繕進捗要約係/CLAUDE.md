# 修繕進捗要約係

ビルダー「物件と連絡の見守り隊」由来。**運用**（2026-12-25 松野さん決定・アイテム520）。毎日10:30に Mac の launchd が動き、AI は呼ばない。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/115](https://jarvis-dashboard-amber.vercel.app/agent-team/115)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_8Oz3uZqP3nmvAm9-3S4MjiaR](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_8Oz3uZqP3nmvAm9-3S4MjiaR)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: [flow_8Oz3uZqP3nmvAm9-3S4MjiaR](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_8Oz3uZqP3nmvAm9-3S4MjiaR)
- 一覧・進捗: [`15_FlowForge全体系_進捗_20261010.md`](../../15_FlowForge全体系_進捗_20261010.md)
- 設計の流れ図（あれば）: [`flow.md`](./flow.md)

## 1. 役割

- やること: パートナーとのやり取りのうち修繕の連絡を読み、相手ごとの進み具合の要約と、返信待ちの一覧を作って知らせる
- 見分け方: 修繕の語がある連絡のうち、**物件の修繕ファイルに載った相手を優先**。語の一致だけの相手は「要確認」
- 返信待ち: 自分の送信が最後で**3日**以上。見る範囲は**直近30日**。要確認の相手は返信待ちに数えない
- やらないこと: 対外送信（催促を含む）・秘密の再掲・勝手な完了 close・本番の記録（OneDrive）への書き込み・**工事の台帳作り**。反映は Slack と `output/` だけ

## 2. 動き出す合図

- [x] 時間（毎日10:30・`com.matsunoma.jarvis.repair-summary-115`）
- [x] 人が頼む（`run --dry-run` は送らない）
- [ ] 何かが届いたら
- [ ] 変化・失敗を見回ったら

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| チャット・検索 | ○ | 人の確認の入口（音声・チャット） |
| 外部連携（API/MCP） | ○ | Slack 投稿だけ（Webhook／Bot）。Gmail には触らない |
| CLI | ○ | `scripts/jarvis_repair_summary_115.py`（読むだけ・AI なし） |
| launchd | ○ | `repair-summary-115` 10:30 |
| ブラウザ | × | |
| 画面操作 | × | 送信・課金は人 |

**人が確かめる**: 外に出す・金・削除。

## 4. 報告先

| 種別 | 行き先 |
|---|---|
| 毎日の報告（件数） | Slack `#report` |
| 返信待ちがある日だけ（相手と日数） | Slack `#consult` |
| 置き場が読めない日 | Slack `#ops` |

### Slack 書き出し（FRIDAY／Jarvis 共通）

| ch | いつ |
|---|---|
| `#report` | 完了・定型・生存確認 |
| `#consult` | 要判断。末尾「次の担当」3行必須 |
| `#ops` | 障害・失敗・枠切れ |

`#consult` 末尾: `次: Grokで続行 | Jarvisに依頼 | 人判断のみ` ＋ `担当メモ` ＋ `橋渡し`  
正本: [`38_Slack書き出し_FRIDAY_Jarvis_20261018.md`](../../38_Slack書き出し_FRIDAY_Jarvis_20261018.md) · [`36_`](../../36_Slack_consult手渡し_次の担当_20261018.md)

## 5. 成果物の置き場

- このフォルダ: `logs/`
- 外部正本: （OneDrive / git-repos — 実装時に記入）

## 6. 作業手順（定時がやる順）

1. 採用済みの基準を読む（読めない時は『読取失敗』と書き、『基準なし』にしない）
2. 修繕の連絡と物件の修繕の記録を読む（読めない時は 0件にしない）
3. 記録にある相手と要確認に分け、返信待ちを出す
4. 要約を `output/` に残す（追跡しない）
5. Slack へ出す。人の確認は音声・チャット

## 6b. 動かし方

```bash
python3 scripts/jarvis_repair_summary_115.py run --dry-run      # 送らない。output/ に dryrun_* を残す
python3 -m unittest scripts/tests/test_repair_summary_115.py
scripts/install_repair_summary_115_launchd.sh                   # 定時の登録（本体リポで実行）
```

- 読むもの: やり取り正本 `P*/5.やり取り.md`・物件の `A*/5.やり取り_修繕.md`・判断ログの写し。
- 書くもの: `output/` と `~/.jarvis_state/115/`（実行記録は件数と状態だけ。`posted.json` で同じ日の二重投稿を防ぐ）。
- 止める: `JARVIS_REPAIR_SUMMARY_115_DISABLE=1`（`.env.jarvis_private`）。ログ: `~/Library/Logs/jarvis_repair_summary_115/`
- 終了コード: success=0・partial=1・failed=2。
- 分かっている限り: 物件の修繕ファイルがまだ薄く、ほとんどの相手が「要確認」に回る（2026-12-25 の試し: 相手8件のうち要確認7件）。修繕ファイルに相手を足すと優先の側に入る。

## 7. 改善ログ

| 日付 | 変更 |
|---|---|
| 2026-10-09 | ビルダー構成に合わせ候補フォルダ作成（ID 115） |
| 2026-12-23 | 試運転版（アイテム520） |
| 2026-12-25 | **運用**（松野さん決定・大佐のおすすめどおり全部）: 定時は launchd 10:30、要確認の分け方、3日・30日、台帳なし、Slack と output/ だけ、#report＋返信待ちの日は #consult、確認は音声・チャット |

## 人に渡す時に変える所

書き方の手本: [`docs/人に渡せる作り_書き方の手本_20261212.md`](../../../人に渡せる作り_書き方の手本_20261212.md)。値はここに書かない。変数の名前は [`config/personal.example.env`](../../../../config/personal.example.env) の「100室」の段。スクリプトは `scripts/jarvis_repair_summary_115.py`、定時は `launchd/repair_summary_115_runner.sh` と `scripts/install_repair_summary_115_launchd.sh`（ラベルの頭は差し替え）。115 自身が持つ個人の値は無い。

- 報告先の Slack … `#report`／`#consult` の Webhook（`SLACK_WEBHOOK_AI_TEAM_REPORT`／`_CONSULT`）。値は Secret
- やり取り正本の置き場 … `YORITOORI_BASE_PATH`（無ければ `JARVIS_ONEDRIVE_ROOT` 配下の既定の場所）。111 と同じ。相手のフォルダ名は `P<数字>_名前`、物件のフォルダ名は `A<数字>_名前`
- 修繕の語（`REPAIR_WORDS`）・さかのぼる日数（`--days`）・返信待ちの日数（`--wait-days`）。相手が変われば直す所
- 未確認: 111 以外の形のやり取り記録（見出しの形が `### 日時｜相手｜向き｜要旨` でない物）

## 入れる物の一覧

- Python 3 の標準ライブラリだけ（追加の入れ物は無い）
- 定時（Mac の launchd）: `scripts/install_repair_summary_115_launchd.sh` を1回実行
- 報告に要る Slack の Webhook（Secret 名は上の「変える所」）
