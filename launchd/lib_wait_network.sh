# shellcheck shell=bash
# launchd の runner から source して使う。Mac が寝起き直後（ネット未接続）に走る回のための待ち。
#
# jarvis_wait_network URL 回数 … URL につながれば 0、回数を使い切れば 1。回数 0 は待たない。
# 間隔は JARVIS_NET_WAIT_STEP_SEC（既定 10秒）。HTTP の状態コードは見ない（届けばよい）。
jarvis_wait_network() {
  local url="$1" tries="$2" i
  (( tries > 0 )) || return 0
  for (( i = 1; i <= tries; i++ )); do
    /usr/bin/curl -s -o /dev/null --max-time 5 "$url" && return 0
    if (( i < tries )); then sleep "${JARVIS_NET_WAIT_STEP_SEC:-10}"; fi
  done
  return 1
}
