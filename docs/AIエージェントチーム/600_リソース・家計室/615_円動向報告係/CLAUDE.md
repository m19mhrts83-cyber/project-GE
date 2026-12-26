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
- [x] 人が頼む: 「円どう？／ドル円」→ **チャットで答える**（`--dry-run`・送信なし。2026-12-22 Q5 A）
- [x] イベント: 前日比 ±3% 以上の急変で `#ops`（定時の本線の中で判定。2026-12-22 Q3 C）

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
| 入口 | Yahoo `USDJPY=X`（`jarvis_trade_common`）。失敗時 Frankfurter（一部成功・記録のみ） |
| 検証 | 取得の直後に `jarvis_yen_validate_615.validate`（0件・30件未満・最終日5日超・値50〜300外・日付の乱れ・件数1割超減 → 書かずに `#ops`） |
| 確認 | 自動報告のみ。売買なし |
| 履歴 | `reports/` ＋ `.jarvis_state/yen_rate_watch.json` |
| 停止 | `disabled` / `JARVIS_YEN_RATE_WATCH_DISABLE=1` |

## 4. 報告先

| 種別 | 行き先 |
|---|---|
| 定例 | Slack `#report` |
| 失敗・検証で止めた・急変（前日比 ±3% 以上） | Slack `#ops`（5行以内。急変は同じ取引日1回） |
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
| 2026-12-21 | 試運転版（dry-run）を追加（§6b）。`flow.json` を実物で埋め直し（n01〜n13・未決は `mark`・問い Q1〜Q8）。本線・定時は変えない |
| 2026-12-22 | 松野さんが Q1〜Q8 に回答（#ai-hub スレッド）。本線の取得直後に検証を足し（Q1 B）、検証失敗を `#ops`（Q2 A・5日）、急変 ±3% を `#ops`（Q3 C・同じ取引日は1回）、予備取得は一部成功で記録のみ（Q4 A）。GHA は state を actions/cache で持ち越す。状態は試運転のまま（Q8） |
| 2026-12-22 | 反映後の GHA 手動実行で検証の段が通った（n=517・正常で投稿なし）。Q8 どおり状態を**運用確認**へ |
| 2026-11-23 | 動作点検。**止まっていなかった**（下記）。グラフの凡例を英語化（GHA に日本語フォントが無く文字化けしていたため）。launchd は導入しない（GHA が本線） |

## 8. 動いているかの見方（2026-11-23 点検）

- **本線は GHA**（`yen-rate-watch.yml`、月・木）。10/19〜11/19 の全10回が成功。Slack `#report` と `/yen`（Supabase）は更新されている。
- リポの `reports/`・`.jarvis_state/yen_rate_watch.json` が 10/17 で止まって見えるのは、GHA の実行環境で書いたファイルが**リポにコミットされない**ため（Artifact `yen-rate-charts` に残る）。止まりではない。
- 動いているかは Slack `#report` の最新投稿か `/yen`、または `gh run list --workflow yen-rate-watch.yml` で見る。
- GHA の定時は混雑で数時間遅れることがある（11/19 は 08:00 の枠が 12:55 JST に実行）。
- launchd（Mac 常駐）は**入れていない**。GHA で足りるため。Mac で控えまで残したい時だけ手動で `--apply`。

## 6b. 試運転版（2026-12-21・余り枠シリーズ③・dry-run のみ）

流れ図 n01〜n13（[`flow.json`](./flow.json)）の番号に合わせた、読むだけの試運転。**2026-12-22 の反映 PR で本線（GHA 月・木）の取得直後に同じ検証を足した（§9）。定時は増やしていない。**

```bash
cd ~/git-repos
python3 scripts/jarvis_yen_trial_615.py trial            # 公開の相場（Yahoo→Frankfurter・無料・キー不要）を読む
python3 scripts/jarvis_yen_trial_615.py trial --sample   # 架空の値で動かす（ネットに出ない）
python3 scripts/jarvis_yen_trial_615.py status           # 直近の要約
python3 -m unittest scripts/tests/test_yen_trial_615.py  # テスト（架空の系列・一時フォルダのみ）
```

| 工程 | 試運転でやること | やらない |
|---|---|---|
| n03 | 停止スイッチ（`JARVIS_YEN_RATE_WATCH_DISABLE`・`JARVIS_YEN_TRIAL_615_DISABLE`・state の disabled） | — |
| n04 | 本線の `fetch_series` で系列を読む。読めなければ**失敗**（0件を成功にしない） | 保存 |
| n05 | 0件・30件未満・最終日が古い（5日超）・値が50〜300の外・日付の乱れ・前回より件数1割超減 → failed。Frankfurter で取れた回は partial | — |
| n06 | 本線の統計・比較・見立て関数を呼ぶ。売買を思わせる語が出たら failed | Tavily ニュース（呼ばない） |
| n07〜n10 | `not_run`（グラフ・reports/・Slack・Supabase `/yen` には書かない／送らない） | 全部 |
| n06 | 急変（前日比 ±3% 以上）を判定。前回知らせた取引日なら repeat | — |
| n11 | 送らず、`would_notify_ops`（失敗・検証失敗・急変で出すはずだったか）だけ記録 | Slack 送信 |

- 記録: `~/.jarvis_state/615/`（`runs/<run_id>.json`・`daily_log.jsonl`・`latest.json`）。公開の相場値と件数・状態だけ。`--sample` は `latest.json` を上書きしない。
- 終了コード: ok／partial／止め＝0、failed＝1。
- 閾値は `scripts/jarvis_yen_validate_615.py` が正（本線と試運転で共通）。5日・#ops（Q2 A）・急変 ±3%（Q3 C）は 2026-12-22 松野さんの決定。30件・50〜300・1割減は試運転からの値。
- 試運転も急変を判定し、出すはずだった `#ops` を `would_notify_ops` に記録する（送らない）。一部成功（予備取得）は記録のみ。
- 状態（Q8）: 2026-12-22 **運用確認**へ上げた。反映 PR #1254 の後、GHA 手動実行で検証の段が通った（n=517・正常で投稿なし・https://github.com/m19mhrts83-cyber/project-GE/actions/runs/50969405645）。

## Slack は異常の時だけ（2026-12-11 松野さん「報告を減らす枠組み」）

下の古い「定例は #report」の記載より、この節が優先。正常・0件・前回と同じ中身は投稿しない。1投稿5行まで。

- 取得できた回は投稿しない。短報は `reports/`・`/yen`・控え（`quiet_reports.jsonl`）。
- 投稿するのは `#ops` の3つだけ: 取得失敗・検証で止めた時（2026-12-22 Q2 A）・急変 前日比 ±3% 以上（Q3 C・同じ取引日は1回）。予備取得の一部成功は出さない（Q4 A）。動いているかは `/yen` か `gh run list --workflow yen-rate-watch.yml` で見る。

## 9. 決定の反映（2026-12-22・松野さん #ai-hub スレッド・アイテム520）

| 問い | 答え | 反映先 |
|---|---|---|
| Q1 見張りの置き場 | B 本線の前に検証だけ足す | `jarvis_yen_rate_watch.py` が取得直後に `jarvis_yen_validate_615.validate`。定時は増やさない |
| Q2 古さと失敗通知 | A 5日・`#ops` | failed はグラフ・控え・/yen を書かずに `#ops`（5行以内）・終了コード1 |
| Q3 急変の通知 | C ±3% で `#ops` | 前日比の絶対値 3% 以上。同じ取引日は1回（state `spike_notified`。GHA は actions/cache で持ち越す） |
| Q4 予備元で取れた回 | A 一部成功（記録のみ） | state `last_verdict: partial`・控えの先頭に注記。`#ops` に出さない |
| Q5 「円どう？」の返し先 | A チャット | `--dry-run` で読み、チャットで答える |
| Q6 控えの置き場 | A 今のまま | /yen と Artifact |
| Q7 ニュース要約 | A 続ける | `METERED_AI_ALLOW` に tavily がある時だけ（試運転は呼ばない） |
| Q8 状態 | B → 1・2 決定済み | 反映後の GHA 手動実行が通ったので 2026-12-22 運用確認へ（registry） |

- 注意: 急変を知らせた取引日は GHA（actions/cache）と Mac（`.jarvis_state/yen_rate_watch.json`）で別々に覚える。Mac で手動 `--push` すると GHA と同じ急変が2回 `#ops` に出うる。手動で見る時は `--dry-run` を使う。

判断ログ: Supabase `owner_decisions`（employee `615_円動向報告係`・target `アイテム520`）に8件。理由は本人の記載なし（補作していない）。

## 人に渡す時に変える所

値はここに書かない（本物は `.env.jarvis_private` か GHA Secret。変数の名前の見本は `config/personal.example.env`、書き方の手本は `docs/人に渡せる作り_書き方の手本_20261212.md`）。

- 変数 `JARVIS_SUPABASE_URL`・`JARVIS_SUPABASE_SERVICE_ROLE_KEY` … 相手の Supabase
- 報告先 … `SLACK_WEBHOOK_AI_TEAM_OPS`・`SLACK_WEBHOOK_AI_TEAM_REPORT`
- 急変とみなす幅（前日比 ±3%）と見る曜日（月・木）… 相手の基準で決め直す
- 止める … 変数 `JARVIS_YEN_RATE_WATCH_DISABLE`
- まだ変数になっていない所 … `scripts/jarvis_yen_rate_watch.py` の文面に本人の呼び名が残る

## 入れる物の一覧

- Python と `matplotlib`・`pyyaml`
- ニュース検索の鍵 `TAVILY_API_KEY`（有料枠の扱いは相手が決める）
- Supabase（`JARVIS_SUPABASE_URL`・`JARVIS_SUPABASE_SERVICE_ROLE_KEY`）と、結果を見る画面 `/yen`
- GHA の定時: `.github/workflows/yen-rate-watch.yml`（月・木 08:00）
- Mac の常駐は要らない
