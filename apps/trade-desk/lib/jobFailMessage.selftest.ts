import assert from "node:assert/strict";
import { describeJobFail } from "./jobFailMessage";

const a = describeJobFail("exit 1", "第一問い合わせの送信");
assert.equal(a.kind, "unknown");
assert.ok(!/exit|\//.test(a.summary));
assert.equal(a.next, "詳細を開く");
assert.equal(describeJobFail("Error: connect ECONNREFUSED").kind, "connect");
assert.equal(describeJobFail("stale_running_reaped").kind, "stale");
assert.equal(describeJobFail("job_type not allowed").nextKind, "settings");
assert.equal(describeJobFail(null).kind, "unknown");
console.log("jobFailMessage selftest ok");
