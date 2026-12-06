# 社員ビルダー（工程を見る・社員を作る）— 第1弾・第2弾 2026-12-06

ダッシュボードの `/agent-team/[id]` で、社員フォルダの `flow.json` から **工程表・フロー図・流れを再生（動画のような再生）・「社員を作る」プロンプト** を出す仕組み。
プロンプトは AI を呼ばずにテンプレート差し込みで作る（同じ `flow.json` から、画面と CLI で同じ文）。

- 決定（2026-12-06 松野さん）: 工程は会話で `flow.json` を直す（画面は見るだけ）／第1弾は 613（見る→プロンプト）と 311（FlowForge から移す試し）／FlowForge は読むだけの保管、磨き上げはチャッピーで `flow.json` を点検／配布は別リポ（今回は作らない）、profile の土台だけ。
- 設計書（Mac のみ）: `~/.jarvis_reports/agent_builder_design_20261206.md`（本体）・`agent_builder_flow_20261206.md`・`agent_builder_prompts_20261206.md`
- 出どころ: プロンプトの構成（並びと進め方）は池田朋弘さん（Workstyle Evolution）のハンズオン「自分専用AIエージェントチーム構築術」の配布プロンプトの型を参考。本文は自作で、原文は写していない。
- いけともさんの原文の型（2026-12-06 松野さん依頼・受講者として了承あり）: 「この社員を作る」の **自分用** は、FlowForge（ハンズオン Day2 の AIオートメーション）の伴走依頼プロンプトの原文に、この社員の値（番号・名前・工程・報告先）を差し込み、後ろに「この家の追加」（flow.json を直す時の決まり・欄A/B・review_log・ガード・判断の記録）を足した文を出す。原文の言い回しは変えない。画面に「出どころ: いけともさんのプロンプトを元にしています（受講者向け）」を1行。
  - 原文は **公開リポに置かない**。置き場は Supabase `agent_prompt_templates`（service_role だけが読める。キー `flowforge_companion`）。元のファイルは非公開の `config/iketomo_prompt_templates.private.json`（project-GE-private に写す）。置き直しは `python scripts/agent_prompt_template_seed.py`（`--check` で形だけ）。
  - 画面はログイン後に `/api/agent-team/prompt?id=<番号>` がサーバー側で型を読み、`lib/iketomoPrompt.ts` で組み立てる。読めない・型が崩れている時は、今までの自作の文に戻る（落ちない）。
  - **配布用（share）とまとまり別は自作の文のまま**（原文を配らない）。点検を頼む文・直す依頼文・工程1つを直す文は、対応する原文が見つからなかったので自作のまま。
  - Supabase を選んだ理由: Vercel のダッシュボードは実行時に非公開リポを読めない（GitHub の鍵が要る）。既に service_role の読み書き（flowforge_edit_queue 等）がある。
  - 写真: `screens_20261206/311_iketomo_*`（act＝概要、prompt＝全文、share＝配布用。pc と sp＝390px）。

## 置き場

| 物 | 場所 | 作り手 |
|---|---|---|
| 工程の正本 | 社員フォルダの `flow.json` | 会話（Claude Code）→ PR |
| 形（契約） | `config/agent_flow.schema.json` | 壊れた flow.json はテスト・sync で止まる |
| 生成器 | `scripts/agent_builder_prompt.py` | プログラム（AI 不使用） |
| FlowForge から移す | `scripts/agent_flow_from_flowforge.py`（読むのは `jarvis_flowforge_share_fetch.py`） | プログラム。`--fill-from-docs` で主体を根拠つきの所だけ埋める。説明欄に「■実行者: …」があれば規則で主体を決める（AI を含む→AI／AI 無しで人を含む→人／それ以外でプログラム→プログラム／1つだけの Slack 等→外部サービス／「AIまたは人」は未確認。元の文字列は executor へ・2026-12-06）。空欄は「未記入」 |
| flow.md の図から移す | `scripts/agent_flow_from_flowmd.py`（FlowForge の無い社員） | プログラム。Mermaid の図だけ。文章だけの図は作らない |
| フォルダのひな形 | `scripts/agent_scaffold.py`（`--dry-run` 既定・既にあるフォルダは触らない） | プログラム |
| 判断ログの写し | `scripts/agent_decisions_sync.py` → `apps/jarvis-dashboard/data/agentDecisions.json`（本文なし） | プログラム（Mac。秘密は .env） |
| profile の読み込み | `scripts/agent_profile.py`（見本＋自分用を重ねる・リポ URL は自動） | 共通部品 |
| 画面用の写し | `apps/jarvis-dashboard/data/agentFlows/<id>.json`・`index.ts`・`builder.json` | 生成器（手で直さない） |
| 変数の見本 | `config/profile.example.yaml`（自分用は `config/profile.yaml`、Git に入れない） | 人 |
| 社員ページの型 | [`社員ページの見せ方の決まり.md`](./社員ページの見せ方の決まり.md)（画面は `/agent-team/<番号>`） | 人（UI/UX の決まり） |
| 流れを再生 | `apps/jarvis-dashboard/lib/agentFlowStory.ts`（場面と字幕）・`components/agent-team/builder/FlowStory.tsx`・再生だけのページ `/agent-team/<番号>/story`・録画 `apps/jarvis-dashboard/scripts/record_flow_story.mjs`（手で動かす） | プログラム（AI 不使用）。決まりは「社員ページの見せ方の決まり」§9 |
| 動く組織図 | `scripts/agent_team_org_chart.py` → `apps/jarvis-dashboard/data/agentOrg.json`（週次で自動・増減がある時だけ）・`components/agent-team/builder/OrgMotion.tsx` | プログラム（手で書かない） |
| 導入の聞き取り | [`導入の聞き取りプロンプト.md`](./導入の聞き取りプロンプト.md)（画面は `/agent-team/setup`） | 自作（型は参考） |
| いけともさんの原文の型 | Supabase `agent_prompt_templates`（原文は公開リポに置かない）・置き直し `scripts/agent_prompt_template_seed.py`・組み立て `apps/jarvis-dashboard/lib/iketomoPrompt.ts` | 原文＝いけともさん（受講者向け）・差し込み＝プログラム |
| デモ画面（ログイン無し・見本だけ） | [`デモ画面.md`](./デモ画面.md)・見本チーム [`見本チーム/`](./見本チーム/)・生成 `scripts/agent_builder_demo.py` → `apps/jarvis-dashboard/demo/data/`・ビルド `AGENT_BUILDER_DEMO=1`（`npm run build:demo`） | プログラム（AI 不使用） |
| 人に渡す（相手の環境に入れる） | 手順書 [`相手の環境に入れる手順.md`](./相手の環境に入れる手順.md)・入れ物を作る `scripts/agent_builder_starter.py --out <空のフォルダ>`・相手が1回だけ動かす `scripts/agent_builder_setup.py`（profile・登記簿・最初の1体・画面のデータ）・写真 `screens_handoff_20261206/` | プログラム（AI 不使用）。テスト `test_agent_builder_starter.py` |
| テスト | `scripts/tests/test_agent_builder.py`・`test_agent_builder_phase2.py`（直書きの検査を含む）・`test_agent_builder_iketomo.py`（写しに原文が無いことの照合を含む） | — |

## 使い方

```bash
python3 scripts/agent_builder_prompt.py --agent 613              # 自分用プロンプト（見本の profile で差し込み）
python3 scripts/agent_builder_prompt.py --agent 613 --mode share # 配布用（変数のまま）
python3 scripts/agent_builder_prompt.py --agent 613 --profile config/profile.yaml  # 自分の値で（画面には出さない）
python3 scripts/agent_builder_prompt.py --agent 613 --mermaid    # 図の元の文字
python3 scripts/agent_builder_prompt.py --export                 # 画面用の写しを作る（status sync でも作る）
python3 scripts/agent_flow_from_flowforge.py --agent 311         # FlowForge の閲覧リンクから下書きへ（既にあれば止まる）
python3 scripts/agent_flow_from_flowforge.py --all --fill-from-docs --dry-run  # 閲覧リンクのある社員を全部（既にある・停止は作らない）
python3 scripts/agent_flow_from_flowforge.py --fill-executor-marks [--dry-run]  # 既にある flow.json の未確認の主体を「■実行者」から埋める（未確認の工程だけ・review_log に1行）
python3 scripts/agent_flow_from_flowmd.py --all --dry-run       # FlowForge の無い社員は flow.md の Mermaid から
python3 scripts/agent_scaffold.py --agent 990 --name 見本係 --room 900_見本室 --flow x/flow.json  # ひな形（見るだけ）→ --write
python3 scripts/agent_decisions_sync.py                         # 判断ログの写し（Mac）→ 続けて --export
python3 scripts/agent_decisions_sync.py --agent 116 --show      # 採用済み基準の本文（画面だけ・書かない）
```

## 直す流れ（画面に何もしなくても反映）

1. 社員詳細の工程の「この工程を直す（依頼文をコピー）」→ Claude Code に貼って会話で直す
2. `flow.json` の差分を PR（`review_log` に日付・中身・元のスレッドのリンクを1行足す）
3. main にマージ → GitHub Actions `agent-team-sync` の `flows` が写しを作り直して commit → Vercel が再ビルド
   - PR のチェックは、flow.json が契約に合わない時だけ赤。写しの作り直し忘れは警告だけ（マージ後に自動で直る）

磨き上げ（別の目）は、社員ページの図の下「全体を別の AI に点検してもらい、直す」で回す（2026-12-06）。画面に、頼んでいる事の概要（見る所6つ・返し方）と全文が出る。

1. 「点検を頼む文」をコピーして外の AI（ChatGPT／Codex）に貼る。思った事があれば、先に「私が思ったこと」の欄に書く（依頼文の最後に足される）
2. 返ってきた指摘を「外の AI の点検結果を貼る」欄に貼り、「直す依頼文」をコピーして 大佐に貼る
3. AI が `flow.json` の差分を作り、PR で反映する（マージで画面の図が変わる。`review_log` に、どの点検と本人の気づきから直したかが1行残る）
4. もう一度 1 で点検する。「はい」が出たら次の段へ。往復は2回までが目安（3回目でも「直してから」なら大佐へ相談）

欄の中身は画面の中で依頼文に差し込むだけで、どこにも送らず保存もしない。依頼文・概要・手順の文は `scripts/agent_builder_prompt.py`（`REVIEW_POINTS`・`REVIEW_REPLY`・`REVIEW_LOOP_STEPS`・`build_fix_request`）が全社員ぶん同じ形で作る。

## 既存社員を作り直さないガード

- 画面: registry に id がある・フォルダがある社員は「社員を作る（既存のため差分だけ）」。停止の社員はボタンを出さない
- プロンプト: 差分モードを明記（フォルダを作り直さない・既存ファイルを上書きしない・番号を振り直さない）
- スクリプト: `agent_flow_from_flowforge.py` は行き先に flow.json があれば何も書かずに止める（上書きの選択肢なし）
- スクリプト: `agent_scaffold.py` は既定が見るだけ。行き先のフォルダ・同じ id のフォルダ・registry の id があれば何も書かずに止まる。registry への追記はしない（人の了承後）

## 他の人に渡す時に変える所（第2弾で直書きを寄せた・2026-12-06）

個人の値は `config/profile.yaml`（Git に入れない）だけに書く。見本 `config/profile.example.yaml` には個人の値を入れない。
ダッシュの写し（`agentTeam.json`・`agentFlows`）は CI と Mac で同じ結果にするため **見本から** 作る。

| 直書きだった物 | 今 | 備考 |
|---|---|---|
| リポの URL（`GITHUB_BLOB`・`repo.web_base`） | 空なら自動（CI は `GITHUB_REPOSITORY`、手元は `git remote origin`） | 他の人のリポでもそのまま |
| FlowForge のログイン用メール（編集リンク 41 行・`flowforge_login_email`） | **消した**。編集リンクは Google のアカウント選択だけ挟む（どのアカウントかは本人が選ぶ） | 画面はメールを使っていなかった |
| FlowForge のログイン名 | `flowforge.login_hint`（見本は空） | 画面は使っていない |
| FlowForge の入口 URL | `flowforge.base_url`（皆が使う公開ツールなので見本に残す） | |
| Drive の写し先（業務アカウントのドメイン入り） | `paths.agent_hub_drive`（profile.yaml）か env `AGENT_HUB_DRIVE`。無ければ写さない | status sync・drive sync とも |
| 権限一覧の注記のトークン名（会社ドメインの断片） | 一般名に | `config/agent_team_permissions.yaml` |
| 判断ログの読み先 | `db.url_env`／`db.key_env`（env の名前）・`secrets.env_file` | 値は .env |

**寄せていない物（理由）**

| 場所 | 中身 | 理由 |
|---|---|---|
| `agentTeam.json` の GitHub リンク（約 300） | リポの持ち主名入りの URL | 公開リポそのものの住所。直書きではなく git remote から作っている |
| `components/agent-team/AgentTeamClient.tsx` 運用タブ | `#report`・`#consult`・`#ops` | 見本と同じ一般名。値を変える人は `chat.channels` と合わせて直す |
| 社員フォルダの CLAUDE.md・scripts（多数） | 個人のパス・チャンネル ID など | 社員ごとの運用文書。ビルダーの外。洗い出しスクリプトは未作成 |
| `config/` の他の YAML（kurashift・freshness など） | 業務アカウントのドメイン・絶対パス | agent-team の外の仕組み。触っていない |

検査: `scripts/tests/test_agent_builder_phase2.py` の `NoPersonalValuesTest` が、agent-team の画面・写し・社員ビルダーのスクリプト・見本・全社員の flow.json に **個人のメールアドレスと絶対パス（/Users/…・GoogleDrive-…）が無い** ことを確かめる。

## 第2弾の結果（2026-12-06）

### ほかの社員の flow.json（全部「下書き」）

- FlowForge から: **30 件作った**（作れない 0）。作らない 11 = 既にある 2（311・613）・停止／廃止 8（313・316・411〜415・813）・registry に無い 1（315-B）
- flow.md の Mermaid から: **5 件作った**（116・319・615・616・715）。作れない 1 = 618（文章だけで図が無い）。614 は既にある
- 主体: 全 346 工程のうち **64 工程を根拠つきで記入**、残りは「未確認」。根拠は各工程の `evidence`（ファイル・行）
  - 決め方（AI で推し量らない）: 文書の「7 プログラム:」形式の記載／図の 👤🤖⚙️☁️／FlowForge の種類 human かつ文書の似た行に人の印／実在するスクリプトに AI の呼び出しが無い→プログラム・有る→AI
  - 文字の似かたで行を当てているので、人が確かめるまで下書き。`confirmed` は「文書で照合（実ログ未確認）」
- 一覧で flow.json のある社員は 3 → 38 に増えた（工程バッジ・詳細の工程表・図・再生・プロンプト）

### 判断ログ

- 「社員を作る」プロンプトの「採用済みの基準」は、写しがあれば **件数と decision_id** を出す。状態は 4 つを混ぜない: 読めた（N 件）／読めた上で 0 件／**読取失敗**（理由・日時）／**未取得**（写しが無い）。配布用は常に未取得
- 採用済み = `rule_accept` で、後の `rule_revert`（同じ `payload.rule_id`）で取り消されていない物。`rule_once`（今回だけ）・提案・見送りは入れない
- 公開の写しに **本文は入れない**（宛先・取引先名が入りうる）。本文は Mac で `--show`
- 本番ビルド（Vercel）は Supabase を読まないので、Mac で `agent_decisions_sync.py` → `--export` → PR の形。読めなかった時は前回の写しを残し `last_attempt` に失敗を書く
- 2026-12-06 の読取: 採用済み 11 件（000・116・211・814・番頭・番頭・ホーク）

### ダッシュボード全体のダーク（報告だけ・広げていない）

`globals.css`（約 6,000 行）に色の直書きが 453 か所、インライン style の色が 25 ファイル、ページは約 40。
agent-team だけ（`agent-builder.css` の `:root:has(.ab-scope)`）はダーク済み。全体は色を変数へ寄せる作業が先で、1 PR では大きすぎるため今回は見送り。

## 社員ページの型 — 2026-12-06 松野さん

社員ページ（`/agent-team/<社員番号>`）を作る・直す時の決まりは **[`社員ページの見せ方の決まり.md`](./社員ページの見せ方の決まり.md)** が正（層の仕分け・フロー図の記法・色と字と余白・ほかのボットが作る時の手順と受け入れ）。見本は **311 送信前品質係**。

要点だけ:

- **上の層（人向け）**: 頭（名前・状態の印・1文）→ 今の状態の帯（出来具合・決める所・未確認・最後に見直した日）→ 要点（いつ動く／何を見る／何を出す・どこへ知らせる）→ 松野さんが決める所 → 仕事の流れ（縦の工程図）→ 図を見たあとにできる事（1工程を直す・全体を点検・プロンプト）。専門用語・ファイル名・ID を出さない
- **フロー図の記法は4つ**: ふつうの流れ＝縦の実線と「→ 番号 へ」／合図・報告＝きっかけの帯とチャンネルの札（報告＝緑・相談＝橙・異常＝赤）／人の判断点＝ひし形と橙／失敗時の戻り＝紫の破線「↩ 番号 に戻る」。工程を押すと、その工程を直す依頼文をコピーできる
- **下の層（詳細・AI 向け・畳む）**: 目次 → AI に渡すデータ（JSON／表でコピー）→ 工程表（開始トリガー → 工程 → 終了報告。`id` つき）→ 履歴 → registry・権限
- 人向けの言い換えは `flow.json` の `plain` と各工程の `plain_title`（ひな形は上の文書の §6）。言い換えは AI が下書きしてよいが、事実は CLAUDE.md・flow.json の根拠にある事だけ。分からない欄は空のまま

経緯: 1回目（PR #861）で二層・報告先をツールとチャンネルに・図の近くにプロンプト。2回目（UI/UX の見直し）で縦の工程図・状態の帯・AI に渡すデータ・見た目の型を決めた。直す前に見つけた所は上の文書の §2。

## まだやっていない事

- 下書き 35 件の「未確認」を実物で埋めて確定にする（各室の工兵・点検は大佐）
- 618 の flow.json（図が無いので、会話で工程を決めてから）
- 社員フォルダ側の直書きの洗い出し（`personal_value_scan.py`）、配布用の別リポ
- ダッシュボード全体のダーク
