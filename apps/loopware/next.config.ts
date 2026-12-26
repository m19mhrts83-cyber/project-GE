import type { NextConfig } from "next";
import path from "node:path";

// 全文表示の純粋関数を隣のDashboardから共用する。
const appSourcesRoot = path.resolve(__dirname, "..");

const nextConfig: NextConfig = {
  reactStrictMode: true,
  turbopack: { root: appSourcesRoot },
  outputFileTracingRoot: appSourcesRoot,
};

export default nextConfig;
