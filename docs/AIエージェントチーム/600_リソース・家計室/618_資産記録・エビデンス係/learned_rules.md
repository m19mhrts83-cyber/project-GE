# ルール帳 — （社員名）

（この社員の提案のどこに効かせるか）。松野さんの判断ログ（owner_decisions）から 314 業務品質監査係が土曜に候補を作り、
loopware で「採用」したものだけを ## 確定ルール に足す（1ルール=1コミット。取り消しは revert）。
読む側: `scripts/jarvis_learned_rules.py`（点検: `python3 scripts/jarvis_learned_rules.py <このファイル>`）。
効かせたルール番号は判断ログの payload.applied_rules に残り、効いたかを週次で数える。

書き方（1行1ルール、| 区切り）:
`- R<社員>-<連番> | hide / boost+N / demote-N / rewrite / keep | 条件 | scope=once/partner/always | v1 YYYY-MM-DD | 根拠 <判断ログid,...> | メモ`
条件は from:addr / from:@domain / domain: / subject: / partner: / lane: / kind:、「&」で複数、「*」で全部。例: `*`

## 確定ルール

（最大10行。まだありません）

## 仮説

（効かせない候補。週次で確かめる）

## 例外

- 2026-11-29 松野さん（#report スレ）：ソニー子ども契約（sony_life_sovani_kids）は金額が小さく当てにしていないので取らない。618 日次報告では未取得に数えず「対象外（本人判断）」と表示（`OWNER_EXCLUDED`）。週次収集器の対象からの削除は未実施（値が無い時は skipped で0埋めしない）。

（keep。確定ルールの hide・demote を打ち消す）

## 参照例

（下書きの手本。相手ごとに2件まで）
