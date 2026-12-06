import Link from "next/link";

export default function DemoNotFound() {
  return (
    <main>
      <h1>ページがありません</h1>
      <p className="meta">
        このデモにあるのは社員ビルダーの画面だけです。<Link href="/agent-team">一覧へ</Link>
      </p>
    </main>
  );
}
