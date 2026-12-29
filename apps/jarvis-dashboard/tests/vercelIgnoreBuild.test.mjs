import test from "node:test";
import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const script = fileURLToPath(new URL("../scripts/vercel_ignore_build.sh", import.meta.url));

function makeRepo(t) {
  const root = mkdtempSync(join(tmpdir(), "vercel-ignore-"));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  const env = { ...process.env };
  for (const k of Object.keys(env)) if (k.startsWith("GIT_") || k.startsWith("VERCEL_")) delete env[k];
  const git = (...a) =>
    execFileSync("git", ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", ...a], { cwd: root, env, encoding: "utf8" }).trim();
  git("init", "-q");
  mkdirSync(join(root, "app"));
  let n = 0;
  const commit = (path) => {
    writeFileSync(join(root, path), String(++n));
    git("add", ".");
    git("commit", "-qm", path);
    return git("rev-parse", "HEAD");
  };
  const run = (prev) =>
    spawnSync("sh", [script], { cwd: join(root, "app"), env: prev === undefined ? env : { ...env, VERCEL_GIT_PREVIOUS_SHA: prev } }).status;
  return { commit, run };
}

test("上限で出そびれた変更は、別フォルダの次の push でビルドされる", (t) => {
  const { commit, run } = makeRepo(t);
  const deployed = commit("app/a");
  commit("app/a"); // 出そびれた変更
  commit("other");
  assert.equal(run(deployed), 1);
});

test("最後に載ってからこのフォルダに変更が無ければ飛ばす", (t) => {
  const { commit, run } = makeRepo(t);
  const deployed = commit("app/a");
  commit("other");
  commit("other");
  assert.equal(run(deployed), 0);
});

test("変数が空ならこれまでどおり直前のコミットと比べる", (t) => {
  const { commit, run } = makeRepo(t);
  commit("app/a");
  commit("other");
  assert.equal(run(), 0);
  assert.equal(run(""), 0);
  commit("app/a");
  assert.equal(run(), 1);
});

test("載ったコミットが手元に無ければビルドする", (t) => {
  const { commit, run } = makeRepo(t);
  commit("app/a");
  commit("other");
  assert.equal(run("0123456789012345678901234567890123456789"), 1);
});

test("vercel.json がこのスクリプトを呼ぶ", () => {
  const config = JSON.parse(readFileSync(new URL("../vercel.json", import.meta.url), "utf8"));
  assert.equal(config.ignoreCommand, "sh scripts/vercel_ignore_build.sh");
});
