#!/bin/sh
# Vercel の ignoreCommand（vercel.json）。終了コード 0＝ビルドを飛ばす・1＝ビルドする。
# 「最後に本番へ載ったコミット」から見て、このフォルダに変更があるかを調べる。
# 直前のコミットだけを見ると、配備の上限で出そびれた変更が次の push で拾われない（アイテム520）。
# 注意: 飛ばした分も Vercel の配備の数には入る。これは配備の数を減らす物ではない。
prev="${VERCEL_GIT_PREVIOUS_SHA:-}"
if [ -z "$prev" ]; then
  prev="HEAD^" # 変数が渡らない時は、これまでと同じ見方
elif ! git cat-file -e "$prev^{commit}" 2>/dev/null; then
  echo "最後に載ったコミットが浅い clone の外。取り残しを避けるためビルドする"
  exit 1
fi
if git diff --quiet "$prev" HEAD -- .; then
  echo "このフォルダに変更なし（$prev から）。飛ばす"
  exit 0
fi
echo "このフォルダに変更あり（$prev から）。ビルドする"
exit 1
