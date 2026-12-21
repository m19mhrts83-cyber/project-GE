# Grok・Macの受け渡しとJarvisBox（正本）

更新: 2026-12-22・581決定。体制の詳しい正本は [78_](../docs/AIエージェントチーム/78_受け渡し体制_20261222.md)。実機設定はこの文書更新だけでは変わらない。

## 現在の基本形

- 受付は大佐、不在時は番頭さん。依頼は #ai-hub の案件スレッド。
- 状態は用途別の既存Supabase表、本人判断はWatch DMと元アイテム、添付・長文はDrive。
- Grokは判断だけ。データ読取・収集・送信・記録はMac・番頭・大佐。DBに書けない担当はスレッドで返し、記録担当1人が反映。
- 同じ案件IDで実行者と記録担当を各1人にする。交代前の担当は止める。

## 移行まで残す箱と中継

admin Drive `【with Grok bot】/` の既存パス・action名は中継との互換のため残す。新しい依頼キュー・業務状態の正本にはしない。

| パス・処理 | 用途 |
|---|---|
| `20_outbox_to_grok/` | 週次材料など既存の出力。平日08:00の空確認停止と出力廃止を混同しない |
| `outbox_to_teams/{re,resource,…}/` | 業務ごとの材料。S2・S9を含め、受け手確認後に仕事単位で移す |
| `10_inbox_from_grok/` | 既存の取込・Mac経由報告。直接Slackを使えない経路の移行完了までは維持 |
| `30_shared_working/` | 手順・貼付素材・候補状況の写し。業務状態の正本ではない |
| `90_archive/` | 既存処理の控え。存在だけで受領・完了の証明にはしない |

Macの `jarvis_bucho_inbox_poll`（15分）は継続。仕事ごとに到達と正本への反映を確認し、失敗したら対象の仕事だけ旧へ戻す。

## アドバイザー週次材料パック（SB · 2026-09〜）

| 項目 | 正 |
|---|---|
| きっかけ | コーチング部長 日曜〜19:00（Drive 先読み → Computer/API） |
| 秘密 | `ADVISOR_WEEKLY_PACK_SECRET`（Computer env／検証用）＋サーバー側 `GSK_API_KEY`。**Grok に GSK を渡さない** |
| 材料の正 | **Drive outbox**（Mac 日曜18:40 launchd）本線。Computer／Vercel API は補助 |
| Journal | **理解の正本**（全文ログではない）。アドバイザーは「Journalに無い重要」をメンション |
| 仕様 | `docs/Grok_アドバイザー週次材料パック_仕様_20260926.md` |

## Grok チャンネル（履歴 · キューと別）

| チャンネル | 用途 |
|---|---|
| **参謀室** | 首脳会議（統括メンバー · 日曜20:00 `@`） |
| **Jarvisボックス** | Jarvis↔ホークの**作業履歴**（ホークのみ · 天気は入れない） |

Drive `20_outbox_to_grok/` はこれまでどおり **仕事キュー**。チャンネルと同名だが混ぜない。

**投稿の識別（Grok ch 本文 · 確定 2026-08-30）**

| 誰が書く | 印 |
|---|---|
| 松野直筆 | **印なし** |
| Jarvis（CDP・手貼り含む） | 先頭 **`[Jarvis]`** |
| Drive MD（`action:`） | 対象外 |

チャンネル **Jarvisボックス** も同じ（履歴でも印を付ける。使い分けしない）。

## Grok Bot Instructions に載せる本文

以下は統括・部長・配下Botに共通。既存の業務別フォーマットは中継の移行まで残す。

```
## 受け渡しの決定（2026-12-22・アイテム581）

- 受付は大佐1本。不在時の代わりの受け手は番頭さん。案件ごとの実行者・記録担当は各1人にする。
- 依頼は #ai-hub の案件スレッド。松野さんの判断は Watch DM の番号返信と元アイテム。すべて同じ案件IDで追う。
- 状態は既存Supabase表（comm_intake・triage_items・owner_decisions・agent_handoffs等）を用途別に使う。添付・長文はDrive。
- Grokは渡された材料で判断だけを行う。データの収集・読取・送信・正本への反映はMac・番頭・大佐の担当。下の旧自己読取・送信・Jarvis固定・Drive日常キュー必須の指示は、この分担で置き換える。
- DBに直接書けない担当は同じ案件スレッドで返し、大佐指定の記録担当1人が反映する。新しい権限や送信了承を付与する決定ではない。
- Grok報告の頭は week_id・rev・supersedes（初版は空欄）。訂正は同じweek_idでrevを上げ、置換前の版をsupersedesに書く。
- Macの15分中継 jarvis_bucho_inbox_poll は継続。仕事ごとの移行確認後にだけ止め、失敗時は旧経路へ戻す。既存の材料箱・中継用フォーマットは移行まで維持する。

- 平日08:00「参謀室・Jarvisボックス」、旧「#ai-hub 呼び出し」、仲介返信17:47は停止予定。停止は松野さん・ホークがGrokアプリで行う。Mac中継を止めない。
- 仲介返信は番頭さんが正式担当。Grokは必要な判断だけ返す。
- Aの週次estateメールは、受領担当がweek_idで本文を開けると確認した後にやめ、#report中継を本筋にする。
- 品質ゲート311の通過は送信了承ではない。既存の送信・削除・課金・資金操作の承認条件を守る。
- 報告の版をMacが判別できるよう、source（またはbot）も既存の同一名で付ける。week_idはISO週（例: YYYY-Www）。
```

Grok本人のDrive・DB操作は要求しない。到達していない材料は大佐側が受け口を確認して渡す。

## Jarvis分身Gmail（誰が「見える」か）

Todoist「通知全員」→ **jarvis@**（`JARVIS_TODOIST_EMAIL`）に通知メール。**読むのは Jarvis のみ**（Gmail API）。

| メンバー | 見えるか | 経路 |
|---|---|---|
| **Jarvis** | 本線 | Gmail API · Todoist API |
| **ホークアイ（参謀）** | **共有** | Drive outbox `target: hawk` · 参謀室／Jarvisボックス · Todoist `要ホーク` |
| **不動産賃貸部長** | **共有** | `outbox_to_teams/re/` · Todoist |
| ほか統括・コーチ | ホーク経由 | jarvis@ ログイン・API は渡さない |

UI 差替手順: Drive `30_shared_working/2026-09-21_Jarvis分身Gmail_フォーク共有/00_松野向け_Grok_UI手順.md`

## 作業セット秘密（Drive・TTL · 2026-10-17）

松野了承のときだけ、**中等級**のログイン等を Drive に一時写ししてよい。

| 等級 | 例 | Drive |
|---|---|---|
| 低 | 住所・物件ハブパス・Googleの**メール役割のみ** | 可（TTL推奨） |
| 中 | 物件ポータル／Dashboard／管理会社マイページの ID・PW | **一時写しのみ**・`expires_on`（既定14日 or 作業完了） |
| 高 | Google/Yahoo **パスワード**・銀行・カード・保険・API/OAuth | **載せない**（Jarvis／`.env.jarvis_private`） |

- 正本は常に Mac `.env.jarvis_private`
- **ホーク**: 期限到来または作業完了で削除。自前不可なら inbox で Jarvis に削除依頼
- チャンネルへの PW・フル秘密の再貼り禁止

## Mac中継の位置づけ

既存の実行スクリプト・launchdは実行基盤。Cursorの会話や担当名を受付責任と同一視しない。本PRでは動かさない。
既存の不動産系メール取込・天気材料・311・S9等は個別の移行確認まで継続する。A週次メールの切替を全メール廃止へ広げない。
Grok報告の先頭はweek_id・rev・supersedes。旧版抑止はPR #1231でマージ済み。

## Claude Code・他ツールとの共通の受け渡し

Claude専用のDrive箱は増やさない。全ツールの受付は大佐、不在時は番頭さん。依頼は #ai-hub、長文・添付はDrive。
ローカル再開索引 `agent-handoff/` は残すが、日常の受付・状態表の代わりにしない。

## 関連

- 索引: `config/grok_org_handoff_index.md`
- ホーク L2: `config/grok_hawk_routine_Jarvisボックス.md`
- Jarvis ルール: `.cursor/rules/jarvis-grok-jarvisbox-fork.mdc`
- Claude 受け渡し: `docs/AIエージェントチーム/43_Claude_Code参加_受け渡し_20261023.md`
