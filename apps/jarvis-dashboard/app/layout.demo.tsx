import type { Metadata, Viewport } from "next";
import Link from "next/link";
import "./globals.css";
import "./theme-jarvis.css";
import "./demo.css";
import { BuilderWordsProvider } from "@/components/agent-team/builder/words";
import { DEMO_WORDS } from "@/demo/demoData";

/**
 * 社員ビルダーのデモ（AGENT_BUILDER_DEMO=1 の時だけビルドに入る。2026-12-06）。
 * ログイン無し・見本データだけ。本番のダッシュボードの他のページ・API・ログインはこのビルドに入らない。
 */
export const metadata: Metadata = {
  title: "社員ビルダー（デモ）",
  description: "AI 社員の仕事の流れを、図と再生で見せるデモ。中身は架空の見本チームです。",
  robots: { index: false, follow: false },
};

export const viewport: Viewport = {
  themeColor: "#0e1520",
};

export default function DemoLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="ja" suppressHydrationWarning>
      <body className="demo-body" suppressHydrationWarning>
        <header className="demo-top">
          <Link href="/agent-team" className="demo-brand">
            社員ビルダー <span className="demo-tag">デモ</span>
          </Link>
          <span className="demo-note">中身は架空の見本チームです（実在の人・会社・物件・金額は入っていません）</span>
        </header>
        <BuilderWordsProvider words={DEMO_WORDS}>{children}</BuilderWordsProvider>
      </body>
    </html>
  );
}
