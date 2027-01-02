#!/bin/zsh
# FlowForge 修正文の待ち箱の見張り（Mac 常駐）の launchd ランナー。
#
# 何をする: scripts/jarvis_flowforge_assistant_paste.py --queue-watch を exec する（AI は呼ばない「プログラム」）。
#   本体は 5 秒ごとに Supabase の待ち箱 flowforge_edit_queue を見て、ChatGPT が MCP（queue_flowforge_edit）で置いた
#   本人了承済みの修正文を1件ずつ拾い、置き場の Chrome で FlowForge の AIアシスタントへ入力・送信し、結果を書き戻す。
#   置かれて 60 分を過ぎた依頼は送らず cancelled、10 分止まった running は error にする（本体の定数）。
#   ★引数なしの実行は本番（待ち箱を書き換え、Chrome を操作して FlowForge へ送る）。確かめるだけなら --check。
#   流れと番号: docs/AIエージェントチーム/54b_FlowForge読取プロキシ_OpenAPI_20261106.md の工程 5
# いつ動く: Mac のログイン時から常駐（KeepAlive・落ちたら 10 秒あけて launchd が起こし直す）。
#   launchd/install_flowforge_edit_queue_launchd.sh が作る plist com.matsunoma.jarvis.flowforge-edit-queue から
#   引数なしで呼ばれる（呼び方は変わらない。入れ直しは要らない）。
#
# 画面: 要る。Selenium は使わない（既定の Python が selenium_env にあるのは Jarvis 共通の置き場だから）。
#   本体は osascript（AppleScript）で「いま開いている画面の Google Chrome」のタブに JavaScript を入れて操作する。
#   画面なし（headless）にはできない（2027-01-02 試した）。理由:
#   - FlowForge のフローは持ち主のブラウザ（Chrome の既定プロフィール）の localStorage にある。headless Chrome は
#     一時プロフィールなら起動する（試した）が、そこにはフローが無く、持ち主でないブラウザで /flows/<id> を開くと
#     空の「新しいフロー」が同じ ID で作られる（本体の「安全」の注意）。プロフィールの写しも別のブラウザ扱いになる
#   - 既定プロフィールは画面の Chrome が使用中（ロック）。同じプロフィールで2つ目の Chrome は起こせない
#   - AppleScript の execute javascript が届くのは画面の Chrome だけ（headless には AppleScript の口が無い）
#   そのため「Mac にログインしていて、Chrome が開いている」ことが前提。画面ロック中でも Apple Events は届く作りだが、
#   ロック中の送信の成否はまだ確かめていない。初回は macOS の「Google Chrome の制御を許可」と、Chrome の
#   「表示 > 開発 / 管理 > Apple Events からの JavaScript を許可」が要る。
#
# 要る設定（どれも省略時は従来どおり。見本: config/flowforge_edit_queue_runner.example.env）:
#   JARVIS_PYTHON / JARVIS_PYTHON_MAC 使う Python（この順に見る。既定: $HOME/selenium_env/venv/bin/python）。要る物は supabase
#   JARVIS_ENV_FILE                   秘密の .env（JARVIS_PRIVATE_ENV_FILE でも可）。指定した時はそれだけを読む。
#                                     省略時は本体が <リポ>/.env.jarvis_private → $HOME/git-repos/.env.jarvis_private の順に、
#                                     最初にある1つを読む（従来どおり）
#   FLOWFORGE_CHROME_PROFILE          置き場の Chrome プロフィール（既定: Default）
#   FLOWFORGE_EDIT_LOCK               編集の共通ロック（既定: $HOME/git-repos/.jarvis_state/flowforge/edit.lock。
#                                     worktree が違っても同じ所を見るため。手元の編集・新規作成と共有）
#   PATH の前に足す場所は固定: $HOME/.local/bin・/opt/homebrew/bin・/usr/local/bin
#   ログ: このランナーはログファイルを書かない。出力は plist の StandardOutPath／StandardErrorPath
#     （既定 $HOME/Library/Logs/jarvis_flowforge_edit_queue/watch.{out,err}.log。install が決める）
#   これらの設定は環境変数で渡す（launchd の plist の EnvironmentVariables か、手で動かす時のシェル）。
#   このランナーは秘密の .env を source しないので、.env に書いても効かない。
# 秘密の読み方: ランナーは秘密を読まない。本体が秘密の .env から JARVIS_SUPABASE_URL と
#   JARVIS_SUPABASE_SERVICE_ROLE_KEY の2つだけを読む（ほかの鍵は読まない・環境変数に既にあればそれを使う）。
#   値はログにも画面にも出さない（--check は有無だけ。本体の「見張りの失敗」の文からも鍵の値は伏せる）。
#
# 使い方:
#   launchd/flowforge_edit_queue_runner.sh --check     # 設定の確かめだけ（通信・更新・Chrome 操作なし）。足りなければ終了コード 1
#   launchd/flowforge_edit_queue_runner.sh --dry-run   # 本体の --queue-list（待ち箱の直近10件を読んで出すだけ。
#                                                      #   書き込み・Chrome 操作なし。Supabase への通信はある）
#   launchd/flowforge_edit_queue_runner.sh             # 本番と同じ（常駐）
#   launchd/flowforge_edit_queue_runner.sh --help      # この説明
# 失敗時の見え方: 終了コードは本体のまま（exec するので launchd が直接受け取る）。Supabase の失敗中は本体が
#   10 秒から 10 秒ずつ延ばして最大 300 秒あけて続ける（watch.out.log に「見張りの失敗」）。1件の送信の失敗は
#   待ち箱の status=error と error 欄に残り、ChatGPT の get_flowforge_edit_status で見える。
#   鍵が無いと本体は「JARVIS_SUPABASE_* 未設定」で 1 を返す（launchd が 10 秒ごとに起こし直す）。
#   Python が見つからない時は 127。まず --check を見る。
# テスト: scripts/tests/test_flowforge_edit_queue_runner.py（偽の Python で動かす。Supabase・Chrome・送信なし）
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"

PASTE="${REPO_DIR}/scripts/jarvis_flowforge_assistant_paste.py"
TEAM_JSON="${REPO_DIR}/apps/jarvis-dashboard/data/agentTeam.json"
REQUIRED_ENV=(JARVIS_SUPABASE_URL JARVIS_SUPABASE_SERVICE_ROLE_KEY)

MODE=run
case "${1:-}" in
  "") ;;
  --check|--dry-run)
    (( $# == 1 )) || { echo "flowforge_edit_queue_runner: $1 はほかの引数と一緒に使えない" >&2; exit 2; }
    MODE="${1#--}" ;;
  -h|--help)
    sed -n '2,/^set -euo/p' "$0" | sed -e '$d' -e 's/^# \{0,1\}//'
    exit 0 ;;
  *)
    echo "flowforge_edit_queue_runner: 知らない引数: $1（--check / --dry-run / --help）" >&2
    exit 2 ;;
esac

export PATH="${HOME}/.local/bin:/opt/homebrew/bin:/usr/local/bin:${PATH}"
PY="${JARVIS_PYTHON:-${JARVIS_PYTHON_MAC:-${HOME}/selenium_env/venv/bin/python}}"

if [[ "$MODE" == check ]]; then
  ng=0
  report() {  # report <0=OK> <文>
    if (( $1 == 0 )); then echo "  OK  $2"; else echo "  NG  $2"; ng=1; fi
  }
  echo "flowforge_edit_queue_runner: --check（通信・更新・Chrome 操作はしない）"

  # 本体の load_env と同じ選び方: 指定があればそれだけ、無ければ既定の2か所の最初にある1つ
  explicit="${JARVIS_ENV_FILE:-${JARVIS_PRIVATE_ENV_FILE:-}}"
  if [[ -n "$explicit" ]]; then
    candidates=("${explicit/#\~/$HOME}")
  else
    candidates=("${REPO_DIR}/.env.jarvis_private" "${HOME}/git-repos/.env.jarvis_private")
  fi
  env_file=""
  for c in "${candidates[@]}"; do
    [[ -f "$c" ]] && { env_file="$c"; break; }
  done
  for name in "${REQUIRED_ENV[@]}"; do
    where=""
    if [[ -n "${(P)name:-}" ]]; then
      where="環境変数"
    elif [[ -n "$env_file" ]] && grep -Eq "^[[:space:]]*(export[[:space:]]+)?${name}[[:space:]]*=[[:space:]]*[^[:space:]]" "$env_file" 2>/dev/null; then
      where="秘密の .env"
    fi
    rc=0; [[ -n "$where" ]] || rc=1
    report $rc "設定 ${name}: $( (( rc == 0 )) && echo "あり（${where}・値は出さない）" || echo 未設定 )"
  done
  if [[ -n "$env_file" ]]; then
    echo "  --  秘密の .env: ${env_file}（本体が上の2つだけを読む）"
  else
    echo "  --  秘密の .env: 見つからない（${candidates[*]}）"
  fi

  py_ok=0; [[ -x "$PY" ]] || py_ok=1
  report $py_ok "Python: ${PY}"
  if (( py_ok == 0 )); then
    rc=0; "$PY" -c 'import supabase' >/dev/null 2>&1 || rc=1
    report $rc "Python に supabase が入っている"
  fi
  rc=0; [[ -f "$PASTE" ]] || rc=1
  report $rc "本体: ${PASTE#${REPO_DIR}/}"
  rc=0; [[ -f "$TEAM_JSON" ]] || rc=1
  report $rc "社員とフローの対応: ${TEAM_JSON#${REPO_DIR}/}"
  rc=0; command -v osascript >/dev/null 2>&1 || rc=1
  report $rc "osascript（Chrome の操作に使う。macOS だけ）"
  chrome=""
  for p in "/Applications/Google Chrome.app" "${HOME}/Applications/Google Chrome.app"; do
    [[ -d "$p" ]] && { chrome="$p"; break; }
  done
  rc=0; [[ -n "$chrome" ]] || rc=1
  report $rc "Google Chrome: ${chrome:-見つからない}（開いているか・ログイン・許可の状態は見ない）"
  echo "  --  置き場のプロフィール: ${FLOWFORGE_CHROME_PROFILE:-Default}"
  echo "  --  編集の共通ロック: ${FLOWFORGE_EDIT_LOCK:-${HOME}/git-repos/.jarvis_state/flowforge/edit.lock}"
  exit $ng
fi

if [[ ! -x "$PY" ]]; then
  echo "flowforge_edit_queue_runner: Python が見つからない: ${PY}（JARVIS_PYTHON で変えられる）" >&2
  exit 127
fi

ARG=--queue-watch
[[ "$MODE" != dry-run ]] || ARG=--queue-list
# 待ち箱（Supabase）の2項目だけを、本体が秘密の .env から読む。ランナーは秘密を読まない・渡さない
exec "$PY" -u "$PASTE" "$ARG"
