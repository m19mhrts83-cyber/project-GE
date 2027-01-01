#!/bin/zsh
# 定額AIの係（Mac 常駐）の launchd ランナー。ダッシュボードの依頼箱 ai_jobs を定額の AI CLI で処理する。
#
# 何をする: 秘密の .env を読み、従量課金の鍵を外してから scripts/jarvis_flat_ai_worker.py を exec する（引数なし＝常駐）。
#   本体は 3 秒ごとに Supabase の ai_jobs を見て、queued を1件ずつ拾い、scripts/jarvis_flat_ai.py の順
#   （ボタン待ち: codex → cursor agent → claude、まとめ: 先に gencode。JARVIS_FLAT_AI_ORDER_* で変えられる）で
#   文章を作って書き戻す。
#   心拍 sync_meta.flat_ai_worker_at を 1 分ごと、3 日超の依頼の削除・15 分止まった依頼の戻しを 10 分ごとにする。
#   ★引数なしの実行は本番（ai_jobs を書き換え、AI CLI を呼ぶ）。確かめるだけなら --check。
# いつ動く: Mac のログイン時から常駐（KeepAlive・落ちたら 10 秒あけて launchd が起こし直す）。
#   launchd/install_flat_ai_worker_launchd.sh が作る plist com.matsunoma.jarvis.flat-ai-worker から引数なしで呼ばれる
#   （呼び方は変わらない。入れ直しは要らない）。
# 画面: 使わない。Selenium・ブラウザ・GUI は起動しない（既定の Python が selenium_env にあるのは Jarvis 共通の置き場だから）。
#   AI はどれも CLI の非対話モード（codex exec / agent -p / claude -p）で動く。「ボタン待ち」はダッシュボードの
#   ボタンで人が待っている依頼のことで、Mac の画面操作ではない。
#   ただし cursor agent と claude のログインは macOS のログインキーチェーンにある（codex は ~/.codex のログイン）。
#   そのため「Mac にログインしている（画面ロック中でもよい）」ことが前提。ログアウト中・SSH だけの完全な画面なしでは
#   キーチェーンが開かずその AI だけ失敗し、次の AI へ回る（全部失敗すると依頼は status=error）。
#   キーチェーンを使う CLI がある以上、ログインなしの完全な画面なしにはできない（2027-01-02 確認）。
#
# 要る設定（どれも省略時は従来どおり。見本: config/flat_ai_worker_runner.example.env）:
#   JARVIS_ENV_FILE                   秘密の .env（既定: <リポ>/.env.jarvis_private。JARVIS_PRIVATE_ENV_FILE でも可）。
#                                     無くても止めない（従来どおり。本体が「JARVIS_SUPABASE_* 未設定」で 1 を返す）
#   JARVIS_PYTHON / JARVIS_PYTHON_MAC 使う Python（この順に見る。既定: $HOME/selenium_env/venv/bin/python）。
#                                     .env に書いても効く。要る物は supabase
#   PATH の前に足す場所は固定: $HOME/.local/bin・/opt/homebrew/bin・/usr/local/bin（AI CLI の置き場。本体も同じ所を探す）
#   本体がそのまま読む物: JARVIS_FLAT_AI_WORKER_DISABLE=1（止める。常駐せず 0 で終わる＝launchd が 10 秒ごとに起こす）・
#     JARVIS_FLAT_AI_ORDER_INTERACTIVE / JARVIS_FLAT_AI_ORDER_BATCH（AI の順）・JARVIS_FLAT_AI_DISABLE（使わない AI）。
#     間隔（3 秒・心拍 60 秒・保持 3 日）は本体の定数。AI の休み（上限時の冷却）は <リポ>/.jarvis_state/flat_ai/state.json
#   ログ: このランナーはログファイルを書かない。出力は plist の StandardOutPath／StandardErrorPath
#     （既定 $HOME/Library/Logs/jarvis_flat_ai/worker.{out,err}.log。install が決める）
# 秘密の読み方: 秘密の .env を zsh の source で読み（set -a・従来どおり）、環境変数で子へ渡す。値はログにも画面にも出さない。
#   必ず要る名前は下の REQUIRED_ENV（Supabase の URL と鍵）。gencode（Genspark）を使う時だけ GSK_API_KEY も。読めない行があっても止まらず、
#   エラー文（値の切れ端が混ざる）は出さずに「読めない行がある」とだけ残す（空白を含む値は引用符で囲む）。
#   従量課金の鍵（下の METERED_KEYS）は .env にあっても外してから本体を起こす（AI はサブスクのログインで動かす）。
#
# 使い方:
#   launchd/flat_ai_worker_runner.sh --check     # 設定の確かめだけ（通信・更新・AI 呼び出しなし）。足りなければ終了コード 1
#   launchd/flat_ai_worker_runner.sh --dry-run   # 本体の --once --dry-run（Supabase の queued を読んで数と AI の状態を出すだけ。
#                                                #   書き込み・AI 呼び出しなし。Supabase への通信はある）
#   launchd/flat_ai_worker_runner.sh             # 本番と同じ（常駐）
#   launchd/flat_ai_worker_runner.sh --help      # この説明
# 失敗時の見え方: 終了コードは本体のまま（exec するので launchd が直接受け取る）。Supabase の失敗中は本体が
#   10 秒から倍々で最大 300 秒あけて続ける（worker.out.log に「worker error」）。AI が全部失敗した依頼は
#   status=error になりダッシュボードに出る。鍵が無いと「JARVIS_SUPABASE_* 未設定」で 1（launchd が起こし直す）。
#   Python が見つからない時は 127。止まった時は Mac 見張りが心拍の古さで気づく。まず --check を見る。
# テスト: scripts/tests/test_flat_ai_worker_runner.py（偽の Python で動かす。Supabase・AI・送信なし）
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"

WORKER="${REPO_DIR}/scripts/jarvis_flat_ai_worker.py"
REQUIRED_ENV=(JARVIS_SUPABASE_URL JARVIS_SUPABASE_SERVICE_ROLE_KEY)
METERED_KEYS=(ANTHROPIC_API_KEY OPENAI_API_KEY GEMINI_API_KEY)

MODE=run
case "${1:-}" in
  "") ;;
  --check|--dry-run)
    (( $# == 1 )) || { echo "flat_ai_worker_runner: $1 はほかの引数と一緒に使えない" >&2; exit 2; }
    MODE="${1#--}" ;;
  -h|--help)
    sed -n '2,/^set -euo/p' "$0" | sed -e '$d' -e 's/^# \{0,1\}//'
    exit 0 ;;
  *)
    echo "flat_ai_worker_runner: 知らない引数: $1（--check / --dry-run / --help）" >&2
    exit 2 ;;
esac

export PATH="${HOME}/.local/bin:/opt/homebrew/bin:/usr/local/bin:${PATH}"

ENV_FILE="${JARVIS_ENV_FILE:-${JARVIS_PRIVATE_ENV_FILE:-${REPO_DIR}/.env.jarvis_private}}"
ENV_STATE="無し"
if [[ -f "$ENV_FILE" ]]; then
  ENV_STATE="読込済み"
  # エラー文には値の切れ端が混ざるので、文は出さず「読めない行がある」とだけ残す
  # （読み方は従来どおり zsh の source。同じ .env を読むほかのランナーと同じ）
  [[ -z "$( (source "$ENV_FILE") 2>&1 >/dev/null || true )" ]] || ENV_STATE="読めない行がある（引用符を確認）"
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE" >/dev/null 2>&1 || true
  set +a
fi
# 従量課金の鍵は係に渡さない（AI はサブスクのログインで動かす）
unset "${METERED_KEYS[@]}"

PY="${JARVIS_PYTHON:-${JARVIS_PYTHON_MAC:-${HOME}/selenium_env/venv/bin/python}}"

# scripts/jarvis_flat_ai.py の _find と同じ探し方（PATH → $HOME/.local/bin → 決まった置き場）
find_cli() {  # find_cli <名前…> [-- <置き場…>]
  local n p
  local -a names extra
  while (( $# )) && [[ "$1" != -- ]]; do names+=("$1"); shift; done
  (( $# )) && shift
  extra=("$@")
  for n in "${names[@]}"; do
    p="$(command -v "$n" 2>/dev/null || true)"
    [[ -n "$p" && -x "$p" ]] && { echo "$p"; return 0; }
  done
  for n in "${names[@]}"; do
    [[ -x "${HOME}/.local/bin/${n}" ]] && { echo "${HOME}/.local/bin/${n}"; return 0; }
  done
  for p in "${extra[@]}"; do
    [[ -x "$p" ]] && { echo "$p"; return 0; }
  done
  return 1
}

if [[ "$MODE" == check ]]; then
  ng=0
  report() {  # report <0=OK> <文>
    if (( $1 == 0 )); then echo "  OK  $2"; else echo "  NG  $2"; ng=1; fi
  }
  echo "flat_ai_worker_runner: --check（通信・更新・AI 呼び出しはしない）"
  rc=0; [[ "$ENV_STATE" == "読込済み" ]] || rc=1
  report $rc "秘密の .env: ${ENV_FILE}（${ENV_STATE}・値は出さない）"
  for name in "${REQUIRED_ENV[@]}"; do
    rc=0; [[ -n "${(P)name:-}" ]] || rc=1
    report $rc "設定 ${name}: $( (( rc == 0 )) && echo あり || echo 未設定 )"
  done
  echo "  --  従量課金の鍵は外してから起こす: ${METERED_KEYS[*]}"
  if [[ "${JARVIS_FLAT_AI_WORKER_DISABLE:-}" == 1 ]]; then
    echo "  --  JARVIS_FLAT_AI_WORKER_DISABLE=1（止めてある。本番は常駐せず 0 で終わる）"
  fi
  py_ok=0; [[ -x "$PY" ]] || py_ok=1
  report $py_ok "Python: ${PY}"
  if (( py_ok == 0 )); then
    rc=0; "$PY" -c 'import supabase' >/dev/null 2>&1 || rc=1
    report $rc "Python に supabase が入っている"
  fi
  rc=0; [[ -f "$WORKER" ]] || rc=1
  report $rc "本体: ${WORKER#${REPO_DIR}/}"
  found=0
  for spec in "codex:codex -- /Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex" \
              "cursor:agent cursor-agent" "claude:claude" "gencode:genspark gsk"; do
    label="${spec%%:*}"
    p="$(find_cli ${=spec#*:} || true)"
    if [[ -n "$p" ]]; then
      found=1; echo "  --  AI CLI ${label}: ${p}（ログイン状態は見ない）"
    else
      echo "  --  AI CLI ${label}: 見つからない（この AI は飛ばされる）"
    fi
  done
  report $(( found ? 0 : 1 )) "AI CLI が1つ以上ある（全部無いと依頼はすべて status=error）"
  exit $ng
fi

[[ "$ENV_STATE" != 読めない* ]] || echo "# env: ${ENV_FILE} は${ENV_STATE}（値は出さない）" >&2
if [[ ! -x "$PY" ]]; then
  echo "flat_ai_worker_runner: Python が見つからない: ${PY}（JARVIS_PYTHON で変えられる）" >&2
  exit 127
fi

ARGS=()
[[ "$MODE" != dry-run ]] || ARGS=(--once --dry-run)
exec "$PY" -u "$WORKER" "${ARGS[@]}"
