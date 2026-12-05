# 社員ビルダー（工程を見る・社員を作る）— 第1弾・第2弾 2026-12-06

ダッシュボードの `/agent-team/[id]` で、社員フォルダの `flow.json` から **工程表・フロー図・▶工程の再生・「社員を作る」プロンプト** を出す仕組み。
プロンプトは AI を呼ばずにテンプレート差し込みで作る（同じ `flow.json` から、画面と CLI で同じ文）。

- 決定（2026-12-06 松野さん）: 工程は会話で `flow.json` を直す（画面は見るだけ）／第1弾は 613（見る→プロンプト）と 311（FlowForge から移す試し）／FlowForge は読むだけの保管、磨き上げはチャッピーで `flow.json` を点検／配布は別リポ（今回は作らない）、profile の土台だけ。
- 設計書（Mac のみ）: `~/.jarvis_reports/agent_builder_design_20261206.md`（本体）・`agent_builder_flow_20261206.md`・`agent_builder_prompts_20261206.md`
- 出どころ: プロンプトの構成（並びと進め方）は池田朋弘さん（Workstyle Evolution）のハンズオン「自分専用AIエージェントチーム構築術」の配布プロンプトの型を参考。本文は自作で、原文は写していない。

## 置き場

| 物 | 場所 | 作り手 |
|---|---|---|
| 工程の正本 | 社員フォルダの `flow.json` | 会話（Claude Code）→ PR |
| 形（契約） | `config/agent_flow.schema.json` | 壊れた flow.json はテスト・sync で止まる |
| 生成器 | `scripts/agent_builder_prompt.py` | プログラム（AI 不使用） |
| FlowForge から移す | `scripts/agent_flow_from_flowforge.py`（読むのは `jarvis_flowforge_share_fetch.py`） | プログラム。`--fill-from-docs` で主体を根拠つきの所だけ埋める。空欄は「未記入」 |
| flow.md の図から移す | `scripts/agent_flow_from_flowmd.py`（FlowForge の無い社員） | プログラム。Mermaid の図だけ。文章だけの図は作らない |
| フォルダのひな形 | `scripts/agent_scaffold.py`（`--dry-run` 既定・既にあるフォルダは触らない） | プログラム |
| 判断ログの写し | `scripts/agent_decisions_sync.py` → `apps/jarvis-dashboard/data/agentDecisions.json`（本文なし） | プログラム（Mac。秘密は .env） |
| profile の読み込み | `scripts/agent_profile.py`（見本＋自分用を重ねる・リポ URL は自動） | 共通部品 |
| 画面用の写し | `apps/jarvis-dashboard/data/agentFlows/<id>.json`・`index.ts`・`builder.json` | 生成器（手で直さない） |
| 変数の見本 | `config/profile.example.yaml`（自分用は `config/profile.yaml`、Git に入れない） | 人 |
| 導入の聞き取り | [`導入の聞き取りプロンプト.md`](./導入の聞き取りプロンプト.md)（画面は `/agent-team/setup`） | 自作（型は参考） |
| テスト | `scripts/tests/test_agent_builder.py`・`test_agent_builder_phase2.py`（直書きの検査を含む） | — |

## 使い方

```bash
python3 scripts/agent_builder_prompt.py --agent 613              # 自分用プロンプト（見本の profile で差し込み）
python3 scripts/agent_builder_prompt.py --agent 613 --mode share # 配布用（変数のまま）
python3 scripts/agent_builder_prompt.py --agent 613 --profile config/profile.yaml  # 自分の値で（画面には出さない）
python3 scripts/agent_builder_prompt.py --agent 613 --mermaid    # 図の元の文字
python3 scripts/agent_builder_prompt.py --export                 # 画面用の写しを作る（status sync でも作る）
python3 scripts/agent_flow_from_flowforge.py --agent 311         # FlowForge の閲覧リンクから下書きへ（既にあれば止まる）
python3 scripts/agent_flow_from_flowforge.py --all --fill-from-docs --dry-run  # 閲覧リンクのある社員を全部（既にある・停止は作らない）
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

磨き上げ（別の目）は社員詳細の「チャッピーに点検を頼む文をコピー」を ChatGPT／Codex に貼る。指摘は最大7件・工程番号つき・1往復で返る形。返ってきた指摘を Claude Code に貼って `flow.json` の差分にする。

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

## 社員ページの型（二層・図→直す→プロンプト）— 2026-12-06 松野さん

社員ページ（`/agent-team/<社員番号>`）を作る・直す時の決まり。見本は **311 送信前品質係**（`flow.json` の `plain` と各工程の `plain_title` が入っている）。

**上の層（松野さんが判断するための物）** — 専門用語・ファイル名・スクリプト名・ID を出さない

| 欄 | 中身 | 元 |
|---|---|---|
| 1文 | この社員は何をするか（送るか・送らないかまで） | `flow.json` の `plain.one_line`（無ければ registry の要約） |
| ⏰ いつ動く | いつ・何のきっかけで動くか | `plain.when`（無ければ CLAUDE.md の合図のチェック） |
| 👀 何を見る | 何を読んで動くか | `plain.looks_at` |
| 📣 何を出す・どこへ知らせる | 先に手順（「Slack で知らせる → #report に…」）、その下に **ツール／チャンネル・画面／何を** の表 | `plain.outputs`・CLAUDE.md の報告先の表（ツールとチャンネルを分ける） |
| 🙋 松野さんが判断する所 | 判断・承認・送信ボタンなど人の場面 | `plain.owner_judges`（無ければ主体が「人」の工程） |
| 人と AI の分担 | 主体ごとの工程数と1行（AI を使う工程はどれか） | `flow.json` の actor |

続けて **① 図を見る → ② 直す → ③ プロンプトを出す** を同じカードに縦に並べる（図のすぐ下に直し方とプロンプト。松野さんは図を見てから依頼するため）。

- 図は最初「やさしい図」（工程名は `plain_title` の平易な動詞・レーンの枠なし）。技術の名前の図は切り替えで出す
- 図の決まり（いけとも式の「開始トリガー／終了報告」に寄せた）: ▶ きっかけ＝緑の丸い箱、📣 Slack の報告先＝六角形の箱（チャンネルごとに1つ）、
  報告の線は色つきの破線（緑＝報告 #report・橙＝相談 #consult・赤＝異常 #ops）。工程の流れの実線と分ける。工程が多い図（20超）は「Slack に知らせる工程」からだけ線を引く

**下の層（折りたたみ「詳細・AI 向け」）** — 正確さ優先・人が読みやすくなくてよい

- 工程表（いけとも式）: **開始トリガー** → 番号つきの工程（種別「AI エージェント／プログラム（AI なし）／人間／外部サービス」：工程名・📣報告先）→ **終了報告**（ツール／チャンネル）。
  工程を開くと入力・やる事・出力・成功／一部／失敗・根拠（ファイルの行番号）・「この工程を直す」
- 再生・版・決まっている事／未確認・見直しの履歴・直す時に読む正本
- registry の中身・Grok 対応・合図と報告の元の表（CLAUDE.md の行のまま）・実行権限

**人向けの言い換えのひな形**（`flow.json` に足す。`config/agent_flow.schema.json` に欄あり）

```json
"plain": {
  "one_line": "〇〇を△△して、□□を知らせる係。送信はしない。",
  "when": ["毎朝7時", "頼まれた時"],
  "looks_at": ["〇〇のメール"],
  "outputs": ["結果の件数を Slack #report へ", "迷う物を Slack #consult へ"],
  "owner_judges": ["#consult に来た物を送るか決める"]
},
"nodes": [{"id": "n01", "title": "（技術の名前のまま）", "plain_title": "メールを読む"}]
```

言い換えは AI が下書きしてよい（実行時に AI を呼ぶわけではない）が、事実は CLAUDE.md・flow.json の根拠にある事だけ。分からない欄は空のまま（画面は「まだ書いていません」）。

直す前に見つけた分かりにくい所（2026-12-06・直した物）: 本題のフローが4枚のカードの下／報告先がチャンネル名だけでツールが無い／スケジュールが内部の言葉で3か所に分散／上から専門用語・ファイル名・ID／
工程表が図より上で長く、図とプロンプトが離れている／図に報告先ときっかけが無く工程名が技術名／松野さんが判断する所と人・AI の分担が無い／状態「運用確認」の意味が出ない／スマホでフローまで長い／報告の重さ（報告・相談・異常）が色で分からない。

## まだやっていない事

- 下書き 35 件の「未確認」を実物で埋めて確定にする（各室の工兵・点検は大佐）
- 618 の flow.json（図が無いので、会話で工程を決めてから）
- 社員フォルダ側の直書きの洗い出し（`personal_value_scan.py`）、配布用の別リポ
- ダッシュボード全体のダーク
