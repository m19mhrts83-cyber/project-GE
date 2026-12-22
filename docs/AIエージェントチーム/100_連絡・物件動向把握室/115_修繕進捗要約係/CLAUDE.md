# 修繕進捗要約係

ビルダー「物件と連絡の見守り隊」由来。**試運転版**（2026-12-23・アイテム520）。読むだけで動く dry-run とテストがある。定時・本番の記録への反映・Slack への送信はまだ無い（未決 U1〜U7）。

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

- やること: パートナーとのやり取りのうち修繕の連絡を読み、相手ごとの進み具合の要約と、まだ返事をもらっていない物（返信待ち）の一覧を作る。人が確かめてから報告する
- やらないこと: 了承なしの対外送信・秘密の再掲・勝手な完了 close・本番の記録（OneDrive の5.やり取り・修繕の索引）への書き込み。工事の台帳は作り直さない（置き場は未決 U4・U5）

## 2. 動き出す合図

- 目安: パートナー確認ついで。元の案は毎日10:30
- [x] 人が頼む（試運転は手で `run --dry-run`）
- [ ] 時間（定時の実行基盤は未決 U1。登録していない）
- [ ] 何かが届いたら
- [ ] 変化・失敗を見回ったら

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| チャット・検索 | ○ | |
| 外部連携（API/MCP） | × | 試運転は Gmail・Slack に触らない |
| CLI | ○ | `scripts/jarvis_repair_summary_115.py`（読むだけ・AI なし） |
| ブラウザ | × | |
| 画面操作 | × | 送信・課金は人 |

**人が確かめる**: 外に出す・金・削除。

## 4. 報告先

| 種別 | 行き先 |
|---|---|
| 完了報告 | Slack `#report` |
| 要判断 | Slack `#consult` |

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

## 6. 作業手順（チェックリスト）

1. 採用済みの基準を読む（読めない時は『読取失敗』と書き、『基準なし』にしない）
2. 修繕の連絡と物件の修繕の記録を読む（読めない時は 0件にしない）
3. 紐付け・要約・返信待ちを出す（試運転は規則だけ。本番の AI の使い方は未決 U4）
4. 下書きを残し、人が確かめる（未決 U7）
5. 報告（試運転は下書きだけ・送らない）

## 6b. 試運転（2026-12-23・アイテム520）

```bash
python3 scripts/jarvis_repair_summary_115.py run --dry-run [--date YYYY-MM-DD] [--days 30] [--wait-days 3]
python3 scripts/jarvis_repair_summary_115.py review     # 未決=赤・仮置き=黄の流れ図（HTML）
python3 -m unittest scripts/tests/test_repair_summary_115.py
```

- 読むもの: やり取り正本 `P*/5.やり取り.md`・物件の `A*/5.やり取り_修繕.md`・判断ログの写し（読むだけ）。
- 書くもの: この社員の `output/`（要約と Slack の下書き。`.gitignore` で追跡しない）と `~/.jarvis_state/115/`（実行記録。件数と状態だけ。相手・物件の名前は書かない）だけ。
- しないもの: Gmail・Slack・Web に触る／送信／本番の記録への書き込み／ログイン／お金／削除／定時の登録。AI も呼ばない。
- 読めない時は 0件にしない（失敗／一部成功と書く）。終了コード: success=0・partial=1・failed=2（工程7は人の確認待ちのため常に partial）。
- 流れ図の印と未決 U1〜U7（選択肢つき）は `flow.json`・`flow.md`、聞き方は `TASK.md`。

## 7. 改善ログ

| 日付 | 変更 |
|---|---|
| 2026-10-09 | ビルダー構成に合わせ候補フォルダ作成（ID 115） |
| 2026-12-23 | 試運転版（アイテム520）: `scripts/jarvis_repair_summary_115.py run --dry-run` とテスト。flow.json の各工程に確定／仮置き／未決の印と根拠、工程10（採用済み基準を読む）、未決 U1〜U7。状態は製作中（運用ではない。試運転） |

## 人に渡す時に変える所

書き方の手本: [`docs/人に渡せる作り_書き方の手本_20261212.md`](../../../人に渡せる作り_書き方の手本_20261212.md)。値はここに書かない。変数の名前は [`config/personal.example.env`](../../../../config/personal.example.env) の「100室」の段。115 は試運転版で、スクリプトは `scripts/jarvis_repair_summary_115.py` だけ（launchd・GHA・設定ファイルは無い。115 自身が持つ個人の値は無い）。

- 報告先の Slack … `#report`／`#consult` の Webhook（`SLACK_WEBHOOK_AI_TEAM_REPORT`／`_CONSULT`）。値は Secret
- やり取り正本の置き場 … `YORITOORI_BASE_PATH`（無ければ `JARVIS_ONEDRIVE_ROOT` 配下の既定の場所）。111 と同じ。相手のフォルダ名は `P<数字>_名前`、物件のフォルダ名は `A<数字>_名前`
- 修繕の語（`REPAIR_WORDS`）・さかのぼる日数（`--days`）・返信待ちの日数（`--wait-days`）は仮置き（U2・U3）。相手が変われば直す所
- 未確認: 111 以外の形のやり取り記録（見出しの形が `### 日時｜相手｜向き｜要旨` でない物）

## 入れる物の一覧

- 試運転に要る物: Python 3 の標準ライブラリだけ（追加の入れ物は無い）
- 未確認: 定時（launchd か GHA か。U1）が決まるまで定時の入れ方は書けない。決まったら 111 の同じ節に合わせて足す
- 本番の報告に要る Slack の Webhook（Secret 名は上の「変える所」）。試運転は使わない
