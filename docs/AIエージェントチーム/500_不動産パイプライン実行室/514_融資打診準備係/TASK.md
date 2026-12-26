# TASK — 514 初版
|項目|値|
|---|---|
|task_id|task_27b0bd701eb4|
|executor|codex|
|status|done（実装、CIはPRで確認）|
|started_at|2026-12-13|

## 目的・背景・確定事項
12/10協議と今回の実装依頼に従い、融資打診表を読取監視し、本人受け渡し案件だけ下書きを準備する。
next_action_dueは全行必須、打診済みは日付と経路両方。購入記録はワムウ、S7は提出パック確認。

## 変更範囲・工程
n01設定 → n02 GET → n03判定 → n04比較 → n05本人依頼 → n06印検査 → n07下書き → n08例外報告。
依頼なしはn05→n08、印なしはn06→n08。修正n07→n05、接続修復n02→n02、翌日n08→n01。
今回の取り直しと本人採用後の次回基準を分離。主体・保存・成功/失敗・判断は同番号のflow.md/jsonを参照。

## 実装要件・受入条件
- 列追加のみの再適用可能migration。案件単位の印で、根拠のない下書きは停止。
- DB GETのみ。日次監視は正常・0件・同一を抑止し、変化した例外は件数4行で内部ai-hubだけ。
- dry-run既定、明示dry-runは副作用なし。送信機能なし、下書きは非公開保存。
- 個別設定一つ、導入一覧と差し替え印、tests。
- 本番適用・対外送信・定期登録・マージ・registry状態変更なし。

## 参考資料
flow.md / flow.json / CLAUDE.md / config/package.md、元migration 20261205_kurashift_re_loan_consults.sql、
workflow-review/README.md、本人の514初版実装依頼。

## 安全・未確認
秘密・物件・相手先・実額・条件を公開しない。終了状態の初版分類は設定で見直し可能。
migrationは未適用、定期案は未登録。印の実データと下書きの本人確認は未実施。
GHA案のstate永続化・並列制御は登録前に要設計。

## 検証・完了報告
実表dry-run: 全2件、打診済み0件、期限切れ0件、確認日空欄0件、未打診印不足0件（2026-12-13 JST、件数のみ）。
PRリンク、印の配置理由、テスト結果、未完了を最終記録する。

ローカル検証: unittest 7件成功、public guard 16ファイル成功、git diff --check成功。
ダッシュの514写しは既存agent_builder_prompt生成器で再生成し、flow.jsonと同期。

## 2026-12-13 CI同期修正（task_40e83290c381）
- run 49047584999 の失敗はagentTeam.jsonの514表示投影の再生成漏れ。
- origin/main 9d99e6661568aad9aa50bc872176b6623d612d95 の追跡ファイルを一時領域へ展開し、CIと同じGITHUB_REPOSITORYで --check成功（agentTeam・40社員flow一致）。main既存のずれではない。
- 指定の --dashboard-only 実行後、変更はagentTeam.jsonの514投影と更新日時だけ。--check成功。
- agents_registry.yamlは変更なし、514 statusは候補のまま。本番適用・定期登録・送信・マージなし。
- push後のCI結果は別途確認する。

## 2026-12-15 定時有効化（アイテム520）
- task_id: task_a0c4f37ddd86 / executor: codex / status: done（登録・実行確認済み、PRチェックは別途確認）
- 了承: 松野さん 12/15「上げる（定時を有効にする）」。毎日07:00 JSTをMac launchdで有効化する。
- 受入条件: 登録、kickstart 1回のexit 0・ログ確認、状態と運用手順更新、PRのチェック確認。
- DBはGETのみ。対外送信・本番DB書込・migration適用・マージは対象外。
- 登録結果: 2026-12-15 12:10 JST、bootstrap成功。kickstartを1回だけ実行し、runs=1・last exit code=0、stdout 0行／stderr 0行。Mac timezone=Asia/Tokyo。
- 次回定時07:00の実発火は未確認。migration・印の実データ・下書きの本人確認は今回も対象外。
- ローカル検証: plist構文OK、既存unittest 7件成功、dashboard/flow同期チェック成功、git diff --check成功。状態マーカーと部門ボードは規約どおり週次自動同期に任せる。
