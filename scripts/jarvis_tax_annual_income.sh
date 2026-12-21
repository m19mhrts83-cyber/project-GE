#!/usr/bin/env bash
# 前年度税込年収（給与・支払金額）を確定申告PDFから算出（ローン申込フォーム用）
# 正本: .env.jarvis_private の TAX_RETURN_*（固定の年収金額は保存しない）
#
# ■ 何をする
#   scripts/jarvis_tax_annual_income.py を呼び、確定申告PDFの「給与」の支払金額を読み取って
#   次の環境変数を export する（source して関数 jarvis_export_annual_income を呼ぶ使い方が本線）。
#     ANNUAL_INCOME / ANNUAL_INCOME_GROSS_YEN（円） / ANNUAL_INCOME_MANYEN（万円・切り捨て） / TAX_RETURN_PDF_PATH
#   失敗した時は4つとも unset し、理由を標準エラーに出して 1 を返す。
#
# ■ 入力（設定）  見本: config/jarvis_tax_annual_income.example.env
#   秘密の .env（既定 <リポ>/.env.jarvis_private。JARVIS_TAX_ENV_FILE → JARVIS_PRIVATE_ENV_FILE で差し替え）の
#     TAX_RETURN_ROOT（必須・確定申告PDFの親フォルダ） / TAX_RETURN_YEAR_DIR / TAX_RETURN_PDF /
#     TAX_RETURN_USE_LATEST_YEAR_DIR（既定 1＝「NNNN年度」フォルダの最新を使う）
#   使う Python: JARVIS_TAX_ANNUAL_INCOME_PYTHON → JARVIS_PYTHON → $HOME/selenium_env/venv/bin/python → PATH の python3
#     （pypdf が入っていれば何でもよい）
#
# ■ 出力
#   source した側の環境変数だけ。ファイルの保存・送信はしない。
#
# ■ 実行例
#   # 他のスクリプトから（例: scripts/jarvis_car_loan_prefill.sh）
#   source scripts/jarvis_tax_annual_income.sh
#   jarvis_export_annual_income || echo "年収を算出できず" >&2
#
#   # 手で確かめる（値を表示するだけ）
#   bash scripts/jarvis_tax_annual_income.sh
#   bash scripts/jarvis_tax_annual_income.sh --pdf /path/to/確定申告書.pdf
#   JARVIS_TAX_ANNUAL_INCOME_DRY_RUN=1 bash scripts/jarvis_tax_annual_income.sh   # 使う Python・.env の場所だけ表示（PDF は読まない）
#
# ■ 画面
#   画面・ブラウザ・Selenium は使わない（pypdf で PDF の文字を読むだけ）。そのまま画面なしで動く。

_JARVIS_TAX_SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# 使う Python を決めて表示する（見つからなければ 1）
_jarvis_tax_resolve_python() {
  local cand
  for cand in "${JARVIS_TAX_ANNUAL_INCOME_PYTHON:-}" "${JARVIS_PYTHON:-}" "${HOME:-}/selenium_env/venv/bin/python"; do
    if [[ -n "$cand" && -x "$cand" ]]; then
      printf '%s\n' "$cand"
      return 0
    fi
  done
  if cand="$(command -v python3 2>/dev/null)" && [[ -n "$cand" ]]; then
    printf '%s\n' "$cand"
    return 0
  fi
  return 1
}

# 秘密の .env の場所（Python 側と同じ順）
_jarvis_tax_env_file() {
  if [[ -n "${JARVIS_TAX_ENV_FILE:-}" ]]; then
    printf '%s\n' "$JARVIS_TAX_ENV_FILE"
  elif [[ -n "${JARVIS_PRIVATE_ENV_FILE:-}" ]]; then
    printf '%s\n' "$JARVIS_PRIVATE_ENV_FILE"
  else
    printf '%s\n' "$(cd "${_JARVIS_TAX_SCRIPT_DIR}/.." && pwd)/.env.jarvis_private"
  fi
}

_jarvis_tax_unset() {
  unset ANNUAL_INCOME ANNUAL_INCOME_MANYEN ANNUAL_INCOME_GROSS_YEN TAX_RETURN_PDF_PATH
}

# 環境変数が読み込まれている前提で ANNUAL_INCOME_* / TAX_RETURN_PDF_PATH を export
# 引数はそのまま Python に渡す（例: --pdf /path/to.pdf）
jarvis_export_annual_income() {
  local py script out
  script="${_JARVIS_TAX_SCRIPT_DIR}/jarvis_tax_annual_income.py"
  if ! py="$(_jarvis_tax_resolve_python)"; then
    echo "⚠️  jarvis_tax_annual_income: Python が見つかりません（JARVIS_TAX_ANNUAL_INCOME_PYTHON か JARVIS_PYTHON で指定）" >&2
    _jarvis_tax_unset
    return 1
  fi
  if [[ ! -f "$script" ]]; then
    echo "⚠️  jarvis_tax_annual_income: 本体が見つかりません: ${script}" >&2
    _jarvis_tax_unset
    return 1
  fi
  # 理由（.env が無い・TAX_RETURN_ROOT 未設定・PDF が無い 等）は Python が標準エラーに1行で出す
  if ! out="$("$py" "$script" --export-shell "$@")"; then
    _jarvis_tax_unset
    return 1
  fi
  # export 行だけを取り込む（表示用の KEY=VALUE 行は捨てる）
  out="$(printf '%s\n' "$out" | grep '^export ' || true)"
  if [[ -z "$out" ]]; then
    echo "⚠️  jarvis_tax_annual_income: 出力に export 行がありません" >&2
    _jarvis_tax_unset
    return 1
  fi
  # shellcheck disable=SC1090
  eval "$out"
}

# 直接実行した時だけ: 値を表示する（source された時は何もしない）
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  set -euo pipefail
  if [[ "${JARVIS_TAX_ANNUAL_INCOME_DRY_RUN:-}" == "1" ]]; then
    if py="$(_jarvis_tax_resolve_python)"; then :; else py="（見つからない）"; fi
    env_file="$(_jarvis_tax_env_file)"
    echo "python=${py}"
    echo "script=${_JARVIS_TAX_SCRIPT_DIR}/jarvis_tax_annual_income.py"
    if [[ -f "$env_file" ]]; then
      echo "env_file=${env_file}（あり）"
    else
      echo "env_file=${env_file}（無い）"
    fi
    exit 0
  fi
  if ! jarvis_export_annual_income "$@"; then
    echo "⚠️  確定申告PDFから年収を算出できませんでした（TAX_RETURN_* を確認）" >&2
    exit 1
  fi
  echo "ANNUAL_INCOME_GROSS_YEN=${ANNUAL_INCOME_GROSS_YEN}"
  echo "ANNUAL_INCOME_MANYEN=${ANNUAL_INCOME_MANYEN}"
  echo "TAX_RETURN_PDF_PATH=${TAX_RETURN_PDF_PATH}"
fi
