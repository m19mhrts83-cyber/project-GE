#!/usr/bin/env node
/**
 * 社員の「流れを再生」を動画ファイル（webm。ffmpeg があれば mp4 も）に書き出す（2026-12-06）。
 * DX 講座などでの紹介用。CI では動かさない・手で動かす。AI は呼ばない（画面の再生をそのまま録画するだけ）。
 *
 *   cd apps/jarvis-dashboard
 *   npm i --no-save playwright && npx playwright install chromium   # 初回だけ
 *
 *   # 1) ログインを1回だけ保存（窓が開くので、いつも通りログインして閉じる）
 *   node scripts/record_flow_story.mjs --login
 *   # 2) 録画（社員番号を並べる。既定は本番の画面）
 *   node scripts/record_flow_story.mjs 311 117
 *   node scripts/record_flow_story.mjs 311 --speed 2 --size 1080x1920 --out ~/Movies/flow
 *
 * 引数:
 *   --base <URL>     画面の場所（既定 https://jarvis-dashboard-amber.vercel.app。手元なら http://localhost:3001）
 *   --out <dir>      出力先（既定 ./story-videos。Git には入れない）
 *   --size <WxH>     画面の大きさ（既定 1280x720。縦の動画は 1080x1920 など）
 *   --speed <n>      再生の速さ 0.5 / 1 / 2（既定 1）
 *   --reduced        動きを減らす設定（紙芝居の切り替え）で録る
 *   --state <file>   ログインの保存先（既定 ~/.jarvis_state/dashboard_story_login.json。リポの外）
 *
 * 録画の対象は /agent-team/<番号>/story?auto=1&rec=1（再生だけのページ）。最後の場面まで行ったら止める。
 */
import { createRequire } from "node:module";
import { existsSync, mkdirSync, renameSync, rmSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { homedir } from "node:os";
import { join, resolve } from "node:path";

const args = process.argv.slice(2);
const opt = (name, def) => {
  const i = args.indexOf(`--${name}`);
  if (i < 0) return def;
  const v = args[i + 1];
  args.splice(i, 2);
  return v;
};
const flag = (name) => {
  const i = args.indexOf(`--${name}`);
  if (i < 0) return false;
  args.splice(i, 1);
  return true;
};
const expand = (p) => resolve(p.replace(/^~(?=\/|$)/, homedir()));

const base = opt("base", "https://jarvis-dashboard-amber.vercel.app").replace(/\/$/, "");
const outDir = expand(opt("out", "./story-videos"));
const [w, h] = opt("size", "1280x720").split("x").map(Number);
const speed = Number(opt("speed", "1"));
const statePath = expand(opt("state", "~/.jarvis_state/dashboard_story_login.json"));
const reduced = flag("reduced");
const login = flag("login");
const ids = args.filter((a) => /^\d{3}$/.test(a));

let chromium;
try {
  ({ chromium } = createRequire(import.meta.url)("playwright"));
} catch {
  console.error("playwright が入っていません。次を1回だけ:\n  npm i --no-save playwright && npx playwright install chromium");
  process.exit(2);
}

if (login) {
  // ログインは人がやる（パスワードや OTP をこのスクリプトは扱わない）。済んだ状態だけを保存する
  mkdirSync(join(statePath, ".."), { recursive: true });
  const browser = await chromium.launch({ headless: false });
  const ctx = await browser.newContext();
  const page = await ctx.newPage();
  await page.goto(`${base}/login`);
  console.log("開いた窓でログインしてください。/agent-team が開けたら自動で保存して閉じます（最長5分）。");
  await page.waitForURL((u) => !u.pathname.startsWith("/login") && !u.pathname.startsWith("/auth"), { timeout: 300_000 });
  await ctx.storageState({ path: statePath });
  await browser.close();
  console.log(`ログインを保存しました: ${statePath}`);
  process.exit(0);
}

if (!ids.length || !w || !h || ![0.5, 1, 2].includes(speed)) {
  console.error("使い方: node scripts/record_flow_story.mjs <社員番号…> [--base URL] [--out dir] [--size WxH] [--speed 0.5|1|2] [--reduced]");
  process.exit(2);
}

mkdirSync(outDir, { recursive: true });
const hasFfmpeg = spawnSync("ffmpeg", ["-version"]).status === 0;
const browser = await chromium.launch();
let failed = 0;
for (const id of ids) {
  const tmp = join(outDir, `.tmp-${id}`);
  const ctx = await browser.newContext({
    viewport: { width: w, height: h },
    recordVideo: { dir: tmp, size: { width: w, height: h } },
    reducedMotion: reduced ? "reduce" : "no-preference",
    colorScheme: "dark",
    ...(existsSync(statePath) ? { storageState: statePath } : {}),
  });
  const page = await ctx.newPage();
  try {
    await page.goto(`${base}/agent-team/${id}/story?rec=1&speed=${speed}`, { waitUntil: "networkidle" });
    if (new URL(page.url()).pathname.startsWith("/login")) throw new Error("ログインが要ります（先に --login）");
    await page.waitForSelector("#flow-story");
    await page.waitForTimeout(600); // 題の絵を少し映してから
    await page.click(".fs-bigplay");
    await page.waitForSelector('#flow-story[data-story-done="1"]', { timeout: 600_000 });
    await page.waitForTimeout(1200); // 最後の字幕を少し残す
    const video = page.video();
    await ctx.close();
    const webm = join(outDir, `flow-story-${id}${reduced ? "-reduced" : ""}.webm`);
    renameSync(await video.path(), webm);
    console.log(`書き出し: ${webm}`);
    if (hasFfmpeg) {
      const mp4 = webm.replace(/\.webm$/, ".mp4");
      const r = spawnSync("ffmpeg", ["-y", "-loglevel", "error", "-i", webm, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart", mp4]);
      console.log(r.status === 0 ? `書き出し: ${mp4}` : "mp4 への変換に失敗（webm はあります）");
    }
  } catch (e) {
    failed += 1;
    console.error(`${id}: 録画できませんでした — ${e.message}`);
    await ctx.close().catch(() => {});
  }
  rmSync(tmp, { recursive: true, force: true });
}
await browser.close();
if (!hasFfmpeg) console.log("mp4 も要る時は ffmpeg を入れてからもう一度（brew install ffmpeg）。webm はそのまま Keynote・ブラウザで再生できます。");
process.exit(failed ? 1 : 0);
