# 総務・DXコーチ材料係

ID: **713**。registry は **候補**のまま（試運転を運用への格上げと扱わない）。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/713](https://jarvis-dashboard-amber.vercel.app/agent-team/713)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_kQekwhhUuGTiEJJGOFu-b2zK](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_kQekwhhUuGTiEJJGOFu-b2zK)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: [flow_kQekwhhUuGTiEJJGOFu-b2zK](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_kQekwhhUuGTiEJJGOFu-b2zK)
- 一覧・進捗: [`15_FlowForge全体系_進捗_20261010.md`](../../15_FlowForge全体系_進捗_20261010.md)
- 設計の流れ図（あれば）: [`flow.md`](./flow.md)

## 役割と試運転（2027-01-02）

- 役割: 仕事の改善と道具の使い方の材料を週ごとに集め、コーチ相談の下書きを作る。**送らない**。相手が誰かは未決 Q1（下の DX 講座の引き継ぎとは別の案件として扱う。重ねるかは Q1 の答えで決める）。
- **試運転**: `scripts/jarvis_dx_coach_pack_trial_713.py`。AI は呼ばない。分類と相談の候補は決まった語による仮置きで、優先度は人が決める。
- **未実装**: 実の指示文・道具の記録の接続、承認の記録（n07）、承認後の反映（n08・n09）、Notion 保存、Slack 投稿、定時。
- 型: 715（週の起動・報告）と 516（dry-run・結果別の報告）。同じシリーズの 712 の試運転と同じ作り。両者の外部書き込みの権限は引き継がない。

```bash
python3 scripts/jarvis_dx_coach_pack_trial_713.py --sample                 # 架空の見本
python3 scripts/jarvis_dx_coach_pack_trial_713.py --input-dir <フォルダ>   # prompts.md と tools.json
python3 -m unittest discover -s scripts/tests -p test_dx_coach_pack_trial_713.py -v
```

Python 3.9 以上。秘密・ネット・画面操作は不要。

## 実行権限・停止条件

- 書く先は `output/<run_id>/`（`--output-root` で変更可）だけ。git に入れない。フォルダ700・ファイル600。下書きを PR・Slack に貼らない。
- 秘密・個人情報・金額・URL らしき行は読み捨て、件数だけ残す。機械の判定なので、取引先名・物件名などは拾えない。入力には入れない。
- 欠けなし＝成功。欠けあり・道具の異常＝部分成功（異常の週は下書きを保留）。材料が両方無い＝失敗。二重起動はロックで停止。
- `--apply`・送信・投稿・削除・DB・Notion・カレンダー・Drive の口は無い。
- 取り直し: n02 の入力を直して新しい run。下書きの直し n07→n05（未接続）。次回の基準は本人が採用した物だけ。

## 未決・仮置き（勝手に確定しない）

正本は [`flow.json`](./flow.json) の `unconfirmed`（Q1〜Q8。1問ずつ選択肢つき）。

## 報告先（追記）

### Slack 書き出し（FRIDAY／Jarvis 共通）

| ch | いつ |
|---|---|
| `#report` | 完了・定型・生存確認 |
| `#consult` | 要判断。末尾「次の担当」3行必須 |
| `#ops` | 障害・失敗・枠切れ |

`#consult` 末尾: `次: Grokで続行 | 大佐に依頼 | 人判断のみ` ＋ `担当メモ` ＋ `橋渡し`  
正本: [`38_Slack書き出し_FRIDAY_Jarvis_20261018.md`](../../38_Slack書き出し_FRIDAY_Jarvis_20261018.md) · [`36_`](../../36_Slack_consult手渡し_次の担当_20261018.md)


## DX講座（初級者向け）の引き継ぎ（2026-11-04）

松野さんの依頼により、Codexが本スレッドの原意・変更・資料・残作業を整理した。案件の正本は `/Users/matsunomasaharu2/git-repos/planning/dx-course-beginner/TASK.md`、ミスレモンの受取口は `/Users/matsunomasaharu2/git-repos/agent-handoff/to_MissLemon/20261104-0657-chappy-dx-beginner-course.md`。今回は引き継ぎ整備であり、713のregistry上の稼働状態は変更しない。詳細を本ファイルへ重複管理しない。

最新の軸は賃貸業務の負担軽減と自動化。月30分で一つの仕事を選び、小さく作り、本人が確認・改善する。基礎の説明は必要な場面へ置き、バイブコーディングのレベルを進行軸にしない。起点はplanning/dx-course-beginner/業務自動化を軸にした講座再構成案_20261104.md。08・09は旧構成の参考資料で、再構成を反映してから生成する。NotebookLM制作と教育の独立区分は継続。受領・資料生成・本番公開は別に確認する。

## 7. 改善ログ

| 日付 | 内容 |
|---|---|
| 2026-11-04 | 将来のツール比較メモへChatGPT／Codex・Claude CodeのiPhoneから頼みやすい利点を追加 |
| 2026-11-04 | 講座の軸を賃貸業務の自動化へ再整理し、全体の段階・初回案・制作要件をplanningと引き継ぎへ記録 |
| 2026-11-04 | プロセス編のツール使い分け案をplanningの将来メモに保存。現行教材・Driveへ反映しない |
| 2026-11-04 | Typelessの整文・要約依頼・修正単語の辞書登録を公式資料で確認し、原稿08・構成09へ補足 |
| 2026-11-04 | 初回を全体像→インプットへ変更し、08・09・実習と引き継ぎ正本を更新 |
| 2026-11-04 | DX初級講座の原意・成果物・残作業を正本TASKへ集約し、ミスレモンの受取口を整備 |
| 2026-10-09 | Phase D スタブ |
| 2027-01-02 | アイテム520: 既存10工程を維持して試運転版（dry-run）とテストを追加。候補のまま |
