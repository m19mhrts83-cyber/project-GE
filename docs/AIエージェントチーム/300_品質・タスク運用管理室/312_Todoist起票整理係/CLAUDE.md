# Todoist起票整理係（312）

**作業を始めたら、まず [`PROGRESS.md`](./PROGRESS.md) を読む**（続き・Phase 状態がここにある）。

**タスク認定・起票整理の入口**。宿題・要対応を塩梅つきで整え、了承後（または L0）に Todoist へ載せる。  
**完了仕分け・確認のみクローズ**は [`313_完了候補確認係`](../313_完了候補確認係/CLAUDE.md)。  
作業フロー正本: [`flow.md`](./flow.md)  
伴走 Phase1: [`docs/phase1-l1-digest.md`](./docs/phase1-l1-digest.md)

### ループウェア（2026-11-07〜）

- 意図: 多ソースから **何をタスクに拾うか** を提案し、判断ログで精度を上げる
- 設計: [`docs/ループウェア_入口設計_20261107.md`](./docs/ループウェア_入口設計_20261107.md)／[`docs/重複タスクまとめ案_設計書.md`](./docs/重複タスクまとめ案_設計書.md)
- UI: **`apps/loopware` `/312`**（Jarvisダッシュに新ルートは足さない。リンクのみ）
- 判断: S05（追記／別作成／登録しない＋どれも違う＋一言）。ログ=`task_loop_*`（Supabase）
- 改善: ツール外で `apps/loopware/prompts/proposal.md`・signals を直す（自動学習しない）
- 拾い漏れ: `scripts/jarvis_todoist_312_miss_scan.py` → `/312?tab=misses`
- iPhone: **Chrome**

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/312](https://jarvis-dashboard-amber.vercel.app/agent-team/312)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_k3luzQfsGTzYu7-2q5fibdXd](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_k3luzQfsGTzYu7-2q5fibdXd)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: [flow_k3luzQfsGTzYu7-2q5fibdXd](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_k3luzQfsGTzYu7-2q5fibdXd)
- 一覧・進捗: [`15_FlowForge全体系_進捗_20261010.md`](../../15_FlowForge全体系_進捗_20261010.md)
- 設計の流れ図: [`flow.md`](./flow.md)
- Cursor コマンド: `/todoist`（起票寄り）／掃除は `/todoist-batch`（313）
- Cursor ルール: `jarvis-todoist-owner-confirm.mdc`／JarvisBox: `jarvis-grok-jarvisbox-fork.mdc`
- メール共有レール: [`116_メール要対応係`](../../100_連絡・物件動向把握室/116_メール要対応係/CLAUDE.md)

## 1. 役割

- **やること**
  - **Todoist起票の本線**（登録動線は [`flow.md`](./flow.md)「Todoistへの登録動線」①②③）
  - **材料ができたとき即**スキャン（SB／会議・111宿題・GenMail・JarvisBox・会話・Slack）
  - いい塩梅仕分け: **L0**静かに／**L1**ダイジェスト（見るだけ）／**L2**個別採用・見送り
  - レーン／ラベル／二重起票の点検・整理（properties＝物件＋PM）
  - **①** L2 採用後（またはチャット了承後）の `create-task` ＋コメント
  - **②③** AI同士・ホーク直入れ／116 Todoist追加済のラベル整理。**完了疑いはダイジェストに載せるまで**（close しない）
  - 定期は取りこぼし保険（横断ダイジェスト）
- **やらないこと**
  - L1一括 create（番号／ボタンは1件ずつ）
  - 了承なしの対外送信・秘密の再掲
  - **完了 close**（→ **313＋オーナー確認二段**）
  - 815 からの自動起票提案
  - GAS 5分 poll（見送り確定 2026-10-22。Slack ボタン本線）

### Slack ボタン（313 同型・2026-10-22）

- digest 投稿: `scripts/jarvis_todoist_312_digest.py` → Block Kit（起票／見送り）
- 署名URL: `/api/g/t312/create|dismiss/…`（`todoist312SlackAction.ts`）
- Interactivity: `consult-action` → `handleT312BlockAction` → Todoist `create`
- 番号返信（`起票して 1,3`）は互換で残す
- GAS PR #118 はクローズ（ボタンで代替）

### 受け渡し

| 係 | 関係 |
|---|---|
| 111 | 取込まで。宿題は即312へ。**create しない** |
| 116 | メール判断UI。**③ Todoist追加**＝共有レール |
| 714 | 会議材料。Action → 312 |
| GenMail | 312ソース（当面チャット提案） |
| ホーク／JarvisBox | **② L0** 直 create 可。Box は整理対象 |
| 313 | 完了側（登録しない） |

## 2. 動き出す合図

- [x] 人が頼む（`/todoist`・「起票整理して」「認定して」「起票して」）
- [x] 何かが届いたら（材料できたとき即: SB／111／JarvisBox／hawk create）
- [x] 時間（取りこぼし保険・当面は相乗り。専用定時は後続）
- [x] 台帳（comm_items）に「やること」が入ったら（2026-11-10〜・お試し）: `jarvis_todoist_312_collect.py` の collect が水曜の回だけ、受信・除外以外・14日以内・new／needs_reply（needs_reply は triage が pending のものだけ）と、自分の送信の「〜します」を最大 `JARVIS_312_COMM_MAX` 件（GHA リポジトリ変数。未設定＝止め、お試し 5）お題にする（source_kind=comm、comm_item_id、source_ref=`comm_items:<id>`）。チャットは依頼・問いかけの形があるものだけ、自動返信・お礼・自分の発言は外す。起票は Nody で選んだものだけ（reflect が Todoist へ、台帳に todoist_task のひもづけ・work_status=waiting）。台帳そのもの（取り込み）は台帳スレッドの担当
- [ ] 変化・失敗を見回ったら（二重疑い・API失敗 → `#ops`）

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| チャット・検索 | ○ | 候補・認定 |
| 外部連携（API/MCP） | ○ | Todoist／Slack |
| CLI | ○ | `jarvis_todoist_api.py`／`jarvis_todoist_sb_propose.py`／inbox poll |
| ブラウザ | △ | 画面照合 |
| 画面操作 | × | 送信・課金は人 |

**人が確かめる**: L2 採用／見送り、116の返信了承、金・対外・削除。L1は把握のみ。L0は操作なし。

### いい塩梅（要約）

| 段 | 操作 |
|---|---|
| L0 | なし（ホーク／AI直入れ・116 Todoist追加済） |
| L1 | ダイジェストを見るだけ（一括 create しない） |
| L2 | 採用／見送り（最大3件/回）。投稿先 `#consult` |

## 4. コメント必須

```
【Jarvis】
サマリ: （出典・期限・ボール・1〜3行）
アウトプット:
- [表示名](https://…)
```

| とき | 必須？ |
|---|---|
| create（了承後） | **必須** |
| レーン／ラベル直し | サマリ1行以上 |
| L1 候補のみ | Todoist コメント不要 |
| 秘密 | **禁止** |

書き手: Jarvis=`【Jarvis】`／FRIDAY=`【FRIDAY】`／ホーク=`【ホーク】`

## 5. 報告先

| 種別 | 行き先 |
|---|---|
| **即時・定期の L1／L2**（確定） | Slack **`#consult`** のみ |
| 完了疑いの列挙 | L1 ダイジェスト等（`#consult`）。close は 313 |
| 起票反映・定型 | `#report`（短く。省略可） |
| API失敗・二重疑い | `#ops` |

書き出し: `【報告】312 Todoist起票整理`／`【相談】312 Todoist起票整理`  
`#consult` 末尾（L2・要判断時）: `次: …` ＋ `担当メモ` ＋ `橋渡し`（[`38_`](../../38_Slack書き出し_FRIDAY_Jarvis_20261018.md)）

受け渡しの正本は [`78_受け渡し体制`](../../78_受け渡し体制_20261222.md)（2026-12-22）。窓口は大佐（不在時は番頭さん）。依頼・進捗は #ai-hub の同じ案件スレッドで案件ID・担当・次の手をそろえる。状態は既存Supabase表、添付・長文はDrive。

## 6. 成果物の置き場

- このフォルダ: `logs/`／`flow.md`
- 外部正本: Todoist／JarvisBox／`config/todoist_projects.yaml`／`config/todoist_extract_signals.yaml`
- メール: triage＋116

## 7. 作業手順（チェックリスト）

1. ソースを読む（即時 or 定期 or 人依頼）
2. 二重・レーン／ラベル点検
3. L0／L1／L2 に仕分け
4. L1→`#consult` ダイジェスト／L2→採用・見送りカード（当面チャット可）
5. 採用・了承後だけ `create-task` ＋コメント
6. 完了疑いは列挙して 313 へ（close しない）

### CLI

```bash
cd ~/git-repos && set -a && source .env.jarvis_private && set +a
~/selenium_env/venv/bin/python scripts/jarvis_todoist_sb_propose.py --latest
~/selenium_env/venv/bin/python scripts/jarvis_todoist_api.py create-task \
  --lane properties --title '[GrandoleI][ミニテック] …' \
  --label GrandoleI,ミニテック \
  --comment '【Jarvis】
サマリ: …
アウトプット:
- [出典](https://…)'
```

## 8. 改善ログ

### 個人設定の受け渡し（2026-12-14）

- `jarvis_todoist_312_collect.py` の Slack 本人・チャンネル・ワークスペースと Gmail アカウントは `config/personal.example.env` の変数で設定する。実値は非公開 env に置く。名前を使う既存の判定・文面は今回の対象外。
- 環境変数が空・未設定なら `scripts/jarvis_personal_config.py` が `JARVIS_ENV_FILE` → 作業リポの `.env.jarvis_private` → ホーム配下 `git-repos/.env.jarvis_private` の順に読む。値の実行・出力はしない。設定が無い collect は API 取得前に変数名だけを示して停止する。
- GHA `todoist-312-collect.yml` は同名のリポジトリ Secrets を渡す。Mac の既存値も非公開 env に退避し、公開コードに実値の既定値を残さない。
- 定時監視の `config/schedule_watch.yaml` は `SCHEDULE_WATCH_LAUNCHD_PREFIX` を読む（`SCHEDULE_WATCH_FAMILY_JOB_PREFIX` は 2026-12-22 から使わない。家族週次の定時ID は頭を外した残りで固定）。空なら同じ非公開 env に戻り、どこにも無ければ設定不足として止める（全定時を誤収集しない）。
- 掃除スキルの引き渡し前提・必要な物は `.agents/skills/todoist-batch-sweep/SKILL.md` の2節を参照。

| 日付 | 変更 |
|---|---|
| 2026-10-09 | ビルダー構成に合わせ候補フォルダ作成（ID 312） |
| 2026-10-19 | コメント必須・`/todoist`・CLI 具体化 |
| 2026-10-19 | 書き手識別 `【Jarvis】` 必須 |
| 2026-10-21 | flow 本線化。認定入口・いい塩梅3段・材料即時・JarvisBox／AI同士 L0・116ボタン区別・closeは313 |
| 2026-10-21 | 確定: L1/L2投稿先=`#consult`／AI完了疑いは312列挙のみ・closeは313＋オーナー確認二段 |
| 2026-10-21 | C確定: 起票本線=312／111は渡しのみ／GenMailをソースに。登録動線①②③を正本に明示 |
| 2026-10-21 | Phase1: `jarvis_todoist_312_digest.py`（L1→#consult→了承後①create） |
| 2026-10-21 | Phase1.5a: チャット残→L1候補ルール `jarvis-chat-open-tasks-312.mdc`（ノイズ抑制・無言create禁止） |
| 2026-10-21 | Phase1＋1.5a **意図OK**（松野）。通しapplyは運用時任意 |
| 2026-10-21 | 運用格上げ確定: A今／B 10-22ソフト／C 初回apply翌日or10-28／D 1.5bはC安定1週後（PROGRESS正本） |
| 2026-10-22 | Phase2: Slack起票／見送りボタン（#127）。GAS #118 クローズ。問合せ Vercel failover（`45_`） |
| 2026-11-10 | 入口に台帳（comm_items）を足す。Slack はそのまま、水曜だけ最大 `JARVIS_312_COMM_MAX` 件。#consult は「Slack N件・メール等 M件」 |

## 714の保存済み候補（2026-11-22承認）

714で抽出済みなら再抽出しない。本人根拠・Notion保存済み・安定候補IDを必須にする。会議候補はL1/L2ともSlackで1件ずつ起票／見送り。見送り・登録済みは永久に再提案しない。同期・排他は既存sync_meta、判断はowner_decisions。照合障害・応答不明は再送せず#ops。従来の他入口とcollect/reflectは維持。契約・停止・復旧・適用境界は [714→312](../../700_コーチング支援室/714_議事録整理係/docs/saved-minutes-to-todo.md)。
| 2026-11-23 | 今週の9件の材料づくりを**日曜 17:00 → 土曜 07:00 JST**（GHA cron `0 22 * * 5`）に変更（松野さん「土曜の午前中に判断したい」）。土曜に作っても対象は次の月曜からの週（`target_monday`）。「結果・残り」は月曜〜作成時点（期日が月曜より前の件）。#consult は「M/D(月) からの週・土曜の午前中に」。318 の③（毎日 10:30）・313（毎日 20:00）は日曜の特別な動きが無いので変更なし。カレンダーは毎朝 6:30 の分を使う |
| 2026-11-23 | 今週の9件に**判断の重さ**（すぐ決まる／じっくり／未判別）を足す（松野さん依頼）。基準は `config/todoist_weekly_weight.yaml`（AI は呼ばない・手がかりは proposed、週1レビューで足し引き）。おすすめは「じっくりは週1件・**火・金のじっくり枠**に同じ件の1回目・2回目」「すぐ決まるは月→水→金に前倒し」。9件の上限は枠の2回を含めて数える（月水金は7件まで）。2件目以降のじっくりは翌週以降の候補へ（理由を表示・締切がこの週の件は例外で月水金へ）。枠には社員1名のフロー磨き込みも入れられる（社員は本人が決める＝`deep_frame.staff_by_week` か /week。Todoist には起票しない）。11/23 の週は 317 コメント拾い。基準が読めない時は全件 未判別・バランスなし（基準なしとは扱わない）。判断ログに `payload.weight`／`weights`、枠は target_type=`weekly_deep_frame` |
| 2026-11-23 | 今週の9件の候補に 318 Todoist消化係の ③（本人の操作が要る）を足す入口: `sync_meta.todoist_318_weekly_handoff`（318 が `--publish` した時だけ・8日より古いものは使わない）。🤖 の件でも候補に入り、理由「318: 本人の操作が要る」＋点数 +20。キーが無ければ従来どおり（`jarvis_todoist_weekly_pick.build_snapshot(handoff=…)`） |
| 2026-11-22 | `todoist_312_digest.json` の最終まとめ時刻が 10/21 で止まって見えた件: 旧 digest の状態ファイルで本線は GHA。ローカル週次（`weekly_pick`）の成功時に `last_run_at`／`last_digest_at` を書くようにした。生存の判断は GHA 実行履歴（315-B） |

### 正常な候補相談の色（2026-12-19）

- collect が候補を正常に保存して Nody の判断を待つ相談は、明示的に黄（判断待ち）を付ける。相談があるだけで稼働不良の赤にしない。停止判定は315-Bが collect の成功履歴と更新周期（最大80時間）で行う。

## 人に渡す時に変える所

値はここに書かない（本物は `.env.jarvis_private` か GHA Secret。変数の名前の見本は `config/personal.example.env`、書き方の手本は `docs/人に渡せる作り_書き方の手本_20261212.md`）。

- Slack の本人・チャンネル・ワークスペース … 変数 `SLACK_OWNER_USER_ID`・`SLACK_CHANNEL_CONSULT`・`SLACK_CHANNEL_AI_HUB`・`SLACK_CHANNEL_REPORT`・`SLACK_WORKSPACE_DOMAIN`
- Gmail のリンク先 … 変数 `GMAIL_ADMIN_EMAIL`・`GMAIL_ESTATE_EMAIL`
- 起票先のプロジェクト・拾う語 … `config/todoist_projects.yaml`・`config/todoist_extract_signals.yaml`
- 拾い漏れを見るフォルダ … 変数 `YORITOORI_BASE_PATH`
- コメントの名乗り … 変数 `TODOIST_312_AUTHOR`（見本ファイルには未掲載）
- まだ変数になっていない所 … `scripts/jarvis_todoist_312_collect.py` の判定・文面に本人の呼び名が残る
- 起票してよいかを決める人 … 候補ごとの了承が前提。相手の決まりに合わせる

## 入れる物の一覧

- Python 3.11 以上と `supabase`（拾い漏れの点検で使う）
- Todoist の API トークン（`TODOIST_API_TOKEN`）・Slack の Bot（`SLACK_BOT_TOKEN`）と Webhook・Supabase（`JARVIS_SUPABASE_URL`・`JARVIS_SUPABASE_SERVICE_ROLE_KEY`）
- GHA の定時: `.github/workflows/todoist-312-collect.yml`（月・水・金 20:30 に集め、日中30分ごとに反映）
- 候補を見て決める画面 Nody（`apps/loopware`。入場の鍵 `LOOPWARE_ACCESS_KEY`）
