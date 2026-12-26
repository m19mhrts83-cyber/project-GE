import type { NextConfig } from "next";
import path from "node:path";

// 隣のDashboardの共用コードと、リポ直下からのVercelビルドを同じ基準にする。
const repositoryRoot = path.resolve(__dirname, "../..");

const nextConfig: NextConfig = {
  reactStrictMode: true,
  turbopack: { root: repositoryRoot },
  outputFileTracingRoot: repositoryRoot,
};

export default nextConfig;
