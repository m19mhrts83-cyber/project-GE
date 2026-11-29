# WeStudy の ID・パスワードを読む（zsh で source して使う）。値は表示しない。
# 順番: 1Password（エージェント保管庫・サービスアカウント）→ 従来の .env → すでに環境変数にある値
#
#   source scripts/westudy_credentials.sh
#   westudy_load_credentials <参照ファイル config/op/westudy.env> <.env 候補>...
#
# 成功: WESTUDY_USER / WESTUDY_PASS を export して 0。失敗: 1。
# どちらの場合も、どこを見て何が読めなかったかを配列 westudy_cred_report に入れる（呼ぶ側が出力する）。
# テスト用の差し替え: OP_BIN（op コマンド）・SECURITY_BIN（キーチェーンを読むコマンド）

typeset -ga westudy_cred_report

_westudy_note() {
  westudy_cred_report+=("# 認証: $*")
}

_westudy_from_1password() {
  local ref_file="$1"
  local op_bin="${OP_BIN:-/usr/local/bin/op}"
  local security_bin="${SECURITY_BIN:-/usr/bin/security}"
  local token key ref value err_file err reason user="" pass=""

  if [[ ! -r "$ref_file" ]]; then
    _westudy_note "1Password: 参照ファイルが読めない: $ref_file"
    return 1
  fi
  if [[ ! -x "$op_bin" ]]; then
    _westudy_note "1Password: op コマンドがない: $op_bin"
    return 1
  fi
  token="$("$security_bin" find-generic-password -a "${USER:-$(id -un)}" -s op-sa-jarvis-agents -w 2>/dev/null)" || token=""
  if [[ -z "$token" ]]; then
    _westudy_note "1Password: サービスアカウントのトークンをキーチェーンから読めない（サービス名 op-sa-jarvis-agents）"
    return 1
  fi

  for key in WESTUDY_USER WESTUDY_PASS; do
    ref="$(sed -n "s/^${key}=//p" "$ref_file" | head -n 1)"
    if [[ -z "$ref" ]]; then
      _westudy_note "1Password: 参照ファイルに ${key} がない: $ref_file"
      return 1
    fi
    err_file="$(mktemp "${TMPDIR:-/tmp}/westudy_op_err.XXXXXX")" || return 1
    # トークンは op にだけ渡す（export しない）
    if value="$(OP_SERVICE_ACCOUNT_TOKEN="$token" "$op_bin" read --no-newline "$ref" 2>"$err_file")"; then
      rm -f "$err_file"
    else
      err="$(head -n 1 "$err_file")"
      rm -f "$err_file"
      case "$err" in
        *"isn't an item"*) reason="項目なし" ;;
        *"does not have a field"*) reason="フィールドなし" ;;
        *"isn't a vault"*) reason="保管庫が見えない" ;;
        *) reason="読み取り失敗: ${err//$token/***}" ;;
      esac
      _westudy_note "1Password: ${reason}（${ref}）"
      return 1
    fi
    if [[ -z "$value" ]]; then
      _westudy_note "1Password: 値が空（${ref}）"
      return 1
    fi
    if [[ "$key" == WESTUDY_USER ]]; then user="$value"; else pass="$value"; fi
  done

  export WESTUDY_USER="$user" WESTUDY_PASS="$pass"
  _westudy_note "1Password から読んだ"
  return 0
}

_westudy_from_env_file() {
  # .env の中の未設定の参照で、表示を捨てたままスクリプトごと落ちないように
  setopt localoptions unset
  local env_file="$1" err reason
  local had_user="${WESTUDY_USER:-}" had_pass="${WESTUDY_PASS:-}"

  # 先に開けるかを確かめて、理由（権限・ファイルなし等）を残す
  if ! err="$(LC_ALL=C /bin/cat "$env_file" 2>&1 >/dev/null)"; then
    case "$err" in
      *"Operation not permitted"*|*"Permission denied"*) reason="権限で読めない（${err##*: }）" ;;
      *"No such file"*) reason="ファイルがない" ;;
      *) reason="読めない（${err##*: }）" ;;
    esac
    _westudy_note ".env: ${reason}: $env_file"
    return 1
  fi

  unset WESTUDY_USER WESTUDY_PASS
  set -a
  # source のエラー表示には値が混じることがあるので捨てる
  source "$env_file" >/dev/null 2>&1
  set +a
  if [[ -n "${WESTUDY_USER:-}" && -n "${WESTUDY_PASS:-}" ]]; then
    export WESTUDY_USER WESTUDY_PASS
    _westudy_note ".env から読んだ: $env_file"
    return 0
  fi
  _westudy_note ".env: WESTUDY_USER / WESTUDY_PASS がそろっていない: $env_file"
  unset WESTUDY_USER WESTUDY_PASS
  [[ -n "$had_user" ]] && export WESTUDY_USER="$had_user"
  [[ -n "$had_pass" ]] && export WESTUDY_PASS="$had_pass"
  return 1
}

westudy_load_credentials() {
  local ref_file="$1" env_file
  shift
  westudy_cred_report=()

  _westudy_from_1password "$ref_file" && return 0
  for env_file in "$@"; do
    _westudy_from_env_file "$env_file" && return 0
  done
  if [[ -n "${WESTUDY_USER:-}" && -n "${WESTUDY_PASS:-}" ]]; then
    export WESTUDY_USER WESTUDY_PASS
    _westudy_note "すでに環境変数にある値を使う"
    return 0
  fi
  _westudy_note "WESTUDY_USER / WESTUDY_PASS をどこからも読めない（上の場所を確認）"
  return 1
}
