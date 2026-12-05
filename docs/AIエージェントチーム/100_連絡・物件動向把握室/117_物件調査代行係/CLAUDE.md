# 物件調査代行係

ID: **117**。Grok の物件調査（S1）の **BCP 係**。状態は **設計中**（実装・定時は無し）。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/117](https://jarvis-dashboard-amber.vercel.app/agent-team/117)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_ImDyYxGnAiO8PZyhWPlHJwoY](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_ImDyYxGnAiO8PZyhWPlHJwoY)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: [flow_ImDyYxGnAiO8PZyhWPlHJwoY](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_ImDyYxGnAiO8PZyhWPlHJwoY) ／ [閲覧](https://flowforge-259747770348.asia-northeast1.run.app/share/aBOZuCfPWyNipGsD)
- フロー（正）: [`flow.md`](./flow.md)
- 前後の係: [`114 物件一次判定係`](../114_物件一次判定係/CLAUDE.md)（振分）・511（問合せ送信）
- S1 の調査項目の正本: `config/grok_property_report_format.md`

## 1. 役割

- やること: S1 が枠切れで止まった日だけ、調査待ちを S1 と同じ項目で調べ、114 の手前へ渡す
- やらないこと: 送信・問合せ・ログイン・資料請求。S1 が動いている日の調査。114／511 の決まりの変更

## 2. 動き出す合図

いずれも**未実装**（案）。

- [ ] 時間: S1稼働日（月・水・金）11:30 の停止点検
- [ ] 何かが届いたら: ホークの止まり予告
- [ ] 人が頼む: 大佐・松野さん

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| チャット・検索 | ○（予定） | 公開情報を読むだけ |
| CLI | ○（予定） | 点検・取込・振分 |
| launchd／定時 | ×（今回は作らない） | |
| ログインが要るブラウザ操作 | × | |
| 送信 | × | |

**人が確かめる**: 工程10（Yes/No）。117が調べた物件（`source=orca`）は114で必ずBにし、511の送信前で止める（2026-12-05 松野さん。114側のコードに反映済み 2026-12-05）。秘密は MD に書かない。公開リポに物件名・取引先名・金額を書かない。

## 4. 報告先

| 種別 | 行き先 |
|---|---|
| 完了・部分成功・失敗・不明 | Slack `#report` |
| 担当の宣言・区別できない時 | Slack `#ai-hub` |

## 5. 成果物の置き場

- 依頼・完了条件: [`TASK.md`](./TASK.md)
- 調査結果: 非公開の場所（[`output/README.md`](./output/README.md)）
- 検証: [`tests/checklist.md`](./tests/checklist.md)

## 6. 作業手順

実装前。手で動かす場合も [`flow.md`](./flow.md) の工程順に従い、未決の点は先に大佐へ確認する。

## 7. 改善ログ

| 日付 | 変更 |
|---|---|
| 2026-12-05 | フォルダ作成・初回フロー（11工程・案）・FlowForge 初期登録（松野さん指示） |
| 2026-12-05 | FlowForge の11工程の説明欄に5項目（実行者・入力・保存先・成功失敗条件・報告先）を追記（案・可視化だけ） |
| 2026-12-05 | 決定（source=orca は必ずB）と大佐コメント（点検は月水金・工程2はweekly-usage判定・工程11は別の枝・担当台帳は .jarvis_state・基準はS1と同じ12月版）を反映（案・可視化だけ） |
