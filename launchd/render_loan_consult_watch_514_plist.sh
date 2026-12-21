#!/bin/zsh
# 514 融資打診の見張りの plist を雛形から作る（書き出すだけ。launchctl の登録・再登録はしない）。
#   launchd/render_loan_consult_watch_514_plist.sh            # 標準出力へ
#   launchd/render_loan_consult_watch_514_plist.sh OUT.plist  # ファイルへ
# 差し替え（config/personal.example.env。無ければ右の既定）:
#   JARVIS_LAUNCHD_LABEL_PREFIX … Label の頭（既定 com.matsunoma。今の登録名と同じ）
#   JARVIS_PYTHON_MAC           … 実行する Python（既定 ~/selenium_env/venv/bin/python）
#   JARVIS_REPO_DIR             … リポの置き場（既定 ~/git-repos）
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
TEMPLATE="${SCRIPT_DIR}/loan-consult-watch-514.plist.template"
LABEL_PREFIX="${JARVIS_LAUNCHD_LABEL_PREFIX:-com.matsunoma}"
PYTHON_BIN="${JARVIS_PYTHON_MAC:-${HOME}/selenium_env/venv/bin/python}"
REPO_DIR="${JARVIS_REPO_DIR:-${HOME}/git-repos}"

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'
  exit 0
fi
for pair in "JARVIS_LAUNCHD_LABEL_PREFIX:${LABEL_PREFIX}" "JARVIS_PYTHON_MAC:${PYTHON_BIN}" "JARVIS_REPO_DIR:${REPO_DIR}" "HOME:${HOME}"; do
  value="${pair#*:}"
  if [[ -z "$value" || "$value" == *"|"* || "$value" == *"&"* || "$value" == *"<"* ]]; then
    echo "# 514 plist 中止: ${pair%%:*} が空か、使えない文字（| & <）を含みます（config/personal.example.env 参照）" >&2
    exit 2
  fi
done
if [[ ! -f "$TEMPLATE" ]]; then
  echo "# 514 plist 中止: 雛形がありません: ${TEMPLATE}" >&2
  exit 2
fi

rendered="$(sed -e "s|__LABEL_PREFIX__|${LABEL_PREFIX}|g" \
  -e "s|__PYTHON__|${PYTHON_BIN}|g" \
  -e "s|__REPO__|${REPO_DIR}|g" \
  -e "s|__HOME__|${HOME}|g" \
  -e '/^<!-- 514 融資打診/,/-->$/d' "$TEMPLATE")"

if [[ $# -ge 1 ]]; then
  print -r -- "$rendered" >"$1"
  echo "wrote $1（未登録。登録は package.md の手順で人が行う）" >&2
else
  print -r -- "$rendered"
fi
