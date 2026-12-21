# TASK — 317 コメント起動係・アイテム520

- task_id: task_cbc17552c4c6
- executor: Chappy（Codex）
- status: done（実装・試運転。本人の未決判断は保留）
- updated: 2026-12-21

## 依頼と範囲

既存317を棚卸しし、flow.jsonの9工程を実物に合わせて埋める。514・613・113の読取専用実装と試運転の型を参照する。本人未決の線・保存先・判断の扱いは仮置きとし、送信・削除・お金・本番状態更新なしで1回試す。PRを作成しチェック緑まで担当。マージしない。

## 完了条件

- [x] 既存dispatch・定時・FB対応の重複確認（新規常駐なし）
- [x] 9工程を補充（番号・元の線維持、U1〜U4は未決）
- [x] 読取試運転実装と副作用・取得失敗・機微情報のテスト
- [x] 実試運転の結果と非公開PNG
- [x] PR作成: [#1211](https://github.com/m19mhrts83-cyber/project-GE/pull/1211)（最新HEADのチェック結果はPRと最終報告で確認）

## 成果物

`scripts/jarvis_comment_trial_317.py`・`scripts/tests/test_comment_trial_317.py`。
試運転結果: `~/git-repos/.jarvis_state/317/`。PNG: `~/git-repos/.jarvis_state/317/review/flow-317.png`。本番のcomment_dispatch.json等は変更しない。

## 未決点

flow.json U1〜U4の各1問と選択肢を参照。registry・スケジュール・本番権限は変更しない。

## 検証（2026-12-21）

- 既存317の関連テストと追加14件: 合計44件成功。
- 実試運転 run=20261221T092524_6f0c49a5: status=ok、Todoist未処理0件、Slack受領済みキャッシュ未対応0件、失敗0件、外部書込0件・AI起動0件。Slackの新着・鮮度は未検証。
- n01〜n04を読取だけ実行。n05〜n09の本番工程はnot_run。n07の試運転記録とn09の画面表示だけ別に確認。
- 保存: `~/git-repos/.jarvis_state/317/runs/20261221T092524_6f0c49a5.json`。本番の稼働・L2完了の確認ではない。
- 参考社員514・613・113のテスト37件も既存venvで成功。Mac標準Pythonにはpython-dotenvが無いため514のテストは既存venvを使う。
- ダッシュボードの工程表と社員一覧を再生成し同期チェック成功。Public guard成功。PNGは1080px幅の縦図で、赤=未決・黄=仮置き・灰=実物照合済。元の線と今回だけの読取迂回を分けた。
