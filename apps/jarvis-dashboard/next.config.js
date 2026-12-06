/**
 * 社員ビルダーのデモ（2026-12-06）: AGENT_BUILDER_DEMO=1 の時は、名前が *.demo.tsx のページだけをビルドする。
 * 入るのは /agent-team の一覧・社員ページ・流れの再生だけ（見本データ demo/data/）。
 * 本番の他のページ・API・ログイン（middleware）・本物の data/ はビルドに入らない。
 * 未設定（本番）の時は今までと同じ設定。
 */
const DEMO = process.env.AGENT_BUILDER_DEMO === "1";

/** @type {import('next').NextConfig} */
const demoConfig = {
  reactStrictMode: true,
  pageExtensions: ["demo.tsx", "demo.ts"],
  poweredByHeader: false,
};

/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  async redirects() {
    return [
      {
        source: "/openchat/health",
        destination: "/openchat",
        permanent: false,
      },
    ];
  },
  experimental: {
    // AutoSnore スクショ2枚（元画像が大きい）を Server Action で受け取る
    serverActions: {
      bodySizeLimit: "8mb",
    },
  },
  // グルコン成果報告の配点 CSV（fs 読込）をサーバレスに同梱
  outputFileTracingIncludes: {
    "/glucon": ["./lib/glucon/scoring_seed.csv"],
    "/*": ["./lib/glucon/scoring_seed.csv"],
  },
};

module.exports = DEMO ? demoConfig : nextConfig;
