# prompt-share（チャプロ代替プロンプト共有）

神大家向けのプロンプト共有アプリ。チャプロ MyPrompt の「通常」相当を自前で提供する。

## 技術

- Next.js 16 + React 19
- Supabase `kamiooya-qa`（service_role。既存 `users` で管理者判定）
- 独自 cookie セッション（HMAC）

## 環境変数

| 変数 | 用途 |
|---|---|
| `SUPABASE_URL` | kamiooya-qa URL |
| `SUPABASE_SERVICE_ROLE_KEY` | service_role |
| `SESSION_SECRET` | セッション署名 |
| `NEXT_PUBLIC_SITE_URL` | 公開URL生成用（例: https://prompt-share.vercel.app） |

## 本番

https://prompt-share-taupe.vercel.app

## 起動

```bash
cd apps/prompt-share
npm install
# .env.local に上記を設定
npm run dev   # http://localhost:3002
```

## ルート

| パス | 内容 |
|---|---|
| `/` | 公開プロンプト一覧 |
| `/g/{slug}` | グループ別一覧 |
| `/p/{token}` | プロンプト利用（変数入力・コピー） |
| `/admin/login` | 管理者ログイン |
| `/admin` | ダッシュボード |
| `/admin/prompts` | プロンプト一覧・編集 |
| `/admin/groups` | グループ管理 |
| `/admin/stats` | 利用統計 |

## DB

`supabase/schema.sql` → `prompt_groups` / `prompts` / `prompt_usage_events`

## 人に渡す時に変える所

値はここに書かない（本物は `.env.jarvis_private` か GHA Secret。変数の名前の見本は `config/personal.example.env`、書き方の手本は `docs/人に渡せる作り_書き方の手本_20261212.md`）。

- 変数 `SUPABASE_URL`・`SUPABASE_SERVICE_ROLE_KEY` … 相手の Supabase（管理者の判定に既存の `users` 表を使う。無ければ用意する）
- 変数 `SESSION_SECRET` … 相手が新しく作る
- 変数 `NEXT_PUBLIC_SITE_URL` … 相手の公開 URL
- 載せるプロンプトとグループ … 作った人の会向けの物。相手の物に入れ替える

## 入れる物の一覧

- Node.js と `npm install`（Next.js・React・Supabase の部品は `package.json`）
- Supabase（表は `supabase/schema.sql`）と Vercel のプロジェクト
- 手元で動かす: `npm run dev`（3002番）
