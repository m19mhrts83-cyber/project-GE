# 615 円動向報告係

ID: **615**。リソース・家計室。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/615](https://jarvis-dashboard-amber.vercel.app/agent-team/615)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: 未作成（[`flow.md`](./flow.md) が当面の正）
- 一覧・進捗: [`15_FlowForge全体系_進捗_20261010.md`](../../15_FlowForge全体系_進捗_20261010.md)

## 1. 役割

- やること: USD/JPY 系列取得・グラフ・短報（Slack `#report`／`reports/`）。円関連ニュースの短要約（任意）。
- やらないこと: FX 売買指図・ブローカー連携・SBIコア売却提案・デイトレ勧誘。

## 2. 動き出す合図

- [x] 時間: GHA 月・木 08:00 JST
- [x] 人が頼む: 「円どう？／ドル円」
- [ ] イベント: （将来・急変閾値で `#ops`）

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| CLI | ○ | `jarvis_yen_rate_watch.py` |
| 外部API | ○ | Yahoo chart／Frankfurter／Tavily（任意） |
| ブラウザ | × | |

**人が確かめる**: 急変時の解釈・保有資産への影響判断。売買は人のみ。

## 設計4点

| 柱 | 内容 |
|---|---|
| 入口 | Yahoo `USDJPY=X`（`jarvis_trade_common`）。失敗時 Frankfurter |
| 確認 | 自動報告のみ。売買なし |
| 履歴 | `reports/` ＋ `.jarvis_state/yen_rate_watch.json` |
| 停止 | `disabled` / `JARVIS_YEN_RATE_WATCH_DISABLE=1` |

## 4. 報告先

| 種別 | 行き先 |
|---|---|
| 定例 | Slack `#report` |
| 失敗 | Slack `#ops` |
| 控え | `reports/YYYY-MM-DD.md`・`reports/charts/` |
| ダッシュ | `/yen`（`yen_rate_daily`＋`watch_status.yen_rate`） |

### Slack 書き出し（FRIDAY／Jarvis 共通）

| ch | いつ |
|---|---|
| `#report` | 完了・定型・生存確認 |
| `#consult` | 要判断。末尾「次の担当」3行必須 |
| `#ops` | 障害・失敗・枠切れ |

`#consult` 末尾: `次: Grokで続行 | Jarvisに依頼 | 人判断のみ` ＋ `担当メモ` ＋ `橋渡し`  
正本: [`38_Slack書き出し_FRIDAY_Jarvis_20261018.md`](../../38_Slack書き出し_FRIDAY_Jarvis_20261018.md) · [`36_`](../../36_Slack_consult手渡し_次の担当_20261018.md)

## 7. 改善ログ

| 日付 | 内容 |
|---|---|
| 2026-10-17 | 新設。Stage A/B 実装 |
| 2026-10-17 | Builder 組織図反映確認（不動産・家計室・共有 `uksxiDIzE1AEckKH`・38体） |
| 2026-10-17 | `flow.md` を614型に拡充（ステップ一覧・FF作り込みメモ）。FFノードは次波 |
| 2026-10-17 | 短報に前日比＋約1ヶ月前＋約1年前の表形式。`reports/` は Markdown 表 |
| 2026-10-17 | Stage C: `/yen`・Supabase日次投影・見立てコメント（売買指図なし） |
| 2026-11-23 | 動作点検。**止まっていなかった**（下記）。グラフの凡例を英語化（GHA に日本語フォントが無く文字化けしていたため）。launchd は導入しない（GHA が本線） |

## 8. 動いているかの見方（2026-11-23 点検）

- **本線は GHA**（`yen-rate-watch.yml`、月・木）。10/19〜11/19 の全10回が成功。Slack `#report` と `/yen`（Supabase）は更新されている。
- リポの `reports/`・`.jarvis_state/yen_rate_watch.json` が 10/17 で止まって見えるのは、GHA の実行環境で書いたファイルが**リポにコミットされない**ため（Artifact `yen-rate-charts` に残る）。止まりではない。
- 動いているかは Slack `#report` の最新投稿か `/yen`、または `gh run list --workflow yen-rate-watch.yml` で見る。
- GHA の定時は混雑で数時間遅れることがある（11/19 は 08:00 の枠が 12:55 JST に実行）。
- launchd（Mac 常駐）は**入れていない**。GHA で足りるため。Mac で控えまで残したい時だけ手動で `--apply`。

## Slack は異常の時だけ（2026-12-11 松野さん「報告を減らす枠組み」）

下の古い「定例は #report」の記載より、この節が優先。正常・0件・前回と同じ中身は投稿しない。1投稿5行まで。

- 取得できた回は投稿しない。短報は `reports/`・`/yen`・控え（`quiet_reports.jsonl`）。
- 投稿するのは取得失敗（`#ops`）だけ。動いているかは `/yen` か `gh run list --workflow yen-rate-watch.yml` で見る。
