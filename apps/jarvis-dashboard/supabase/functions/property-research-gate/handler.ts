// 物件調査の担当権と回の記録を、外の担当（ホーク・番頭さん）が「追加だけ」で書く口。
// できるのは claim_take / claim_release / run_insert の3つだけ。表の読み書きはしない。
// 呼び手（actor）は鍵だけで決める。本文で名乗っても使わない（そういう項目は 400）。
// 公開リポの流儀: 物件名・URL・金額が入りうる自由記入の欄は受け付けない。

export const KEY_HEADER = 'x-gate-key';
export const ACTORS = ['hawk', 'banto'] as const;
export type Actor = (typeof ACTORS)[number];

const KEY_ENV: Record<Actor, string> = {
  hawk: 'PROPERTY_GATE_KEY_HAWK',
  banto: 'PROPERTY_GATE_KEY_BANTO',
};
const MIN_KEY_LENGTH = 32;
const MAX_BODY_CHARS = 16_384;
const RUN_DATE_BACK_DAYS = 7;

export type Op = 'claim_take' | 'claim_release' | 'run_insert';
export type GateDeps = {
  env: (name: string) => string | undefined;
  rpc: (op: Op, params: Record<string, unknown>) => Promise<unknown>;
  now?: () => Date;
};

class Reject extends Error {
  field: string;
  constructor(field: string) {
    super(field);
    this.field = field;
  }
}

function reply(status: number, data: Record<string, unknown>): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
  });
}

async function digest(value: string): Promise<Uint8Array> {
  return new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(value)));
}

async function sameSecret(a: string, b: string): Promise<boolean> {
  const [x, y] = await Promise.all([digest(a), digest(b)]);
  let diff = 0;
  for (let i = 0; i < x.length; i += 1) diff |= x[i] ^ y[i];
  return diff === 0;
}

/** 鍵から呼び手を決める。未設定・短すぎ・2者で同じ鍵は、その呼び手を通さない。 */
export async function actorOfKey(key: string, env: GateDeps['env']): Promise<Actor | null> {
  if (key.length < MIN_KEY_LENGTH) return null;
  const hits: Actor[] = [];
  for (const actor of ACTORS) {
    const expected = env(KEY_ENV[actor]) ?? '';
    if (expected.length >= MIN_KEY_LENGTH && (await sameSecret(key, expected))) hits.push(actor);
  }
  return hits.length === 1 ? hits[0] : null;
}

type Body = Record<string, unknown>;

function jstDate(now: Date): string {
  return new Date(now.getTime() + 9 * 3600_000).toISOString().slice(0, 10);
}

function oneOf<T extends string>(body: Body, field: string, allowed: readonly T[], fallback?: T): T {
  const v = body[field] ?? fallback;
  if (typeof v !== 'string' || !allowed.includes(v as T)) throw new Reject(field);
  return v as T;
}

function optionalOneOf<T extends string>(body: Body, field: string, allowed: readonly T[]): T | null {
  return body[field] == null ? null : oneOf(body, field, allowed);
}

function intIn(body: Body, field: string, min: number, max: number, fallback: number): number {
  const v = body[field] ?? fallback;
  if (typeof v !== 'number' || !Number.isInteger(v) || v < min || v > max) throw new Reject(field);
  return v;
}

function flag(body: Body, field: string): boolean {
  const v = body[field] ?? false;
  if (typeof v !== 'boolean') throw new Reject(field);
  return v;
}

/** run_id は「呼び手の名前-」で始める。ほかの担当の run_id を先に使えないようにする。 */
function runId(body: Body, actor: Actor): string {
  const v = body.run_id;
  if (typeof v !== 'string' || !new RegExp(`^${actor}-[A-Za-z0-9_-]{1,80}$`).test(v)) throw new Reject('run_id');
  return v;
}

/** 状態や理由は短い英数字の符号だけ（自由記入にしない）。 */
function code(body: Body, field: string): string | null {
  const v = body[field];
  if (v == null) return null;
  if (typeof v !== 'string' || !/^[a-z0-9_]{1,40}$/.test(v)) throw new Reject(field);
  return v;
}

function timestamp(body: Body, field: string): string | null {
  const v = body[field];
  if (v == null) return null;
  if (typeof v !== 'string' || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2})$/.test(v)
    || Number.isNaN(Date.parse(v))) throw new Reject(field);
  return v;
}

function runDate(body: Body, now: Date): string {
  const today = jstDate(now);
  const v = body.run_date ?? today;
  const oldest = jstDate(new Date(now.getTime() - RUN_DATE_BACK_DAYS * 86400_000));
  if (typeof v !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(v) || v < oldest || v > today) throw new Reject('run_date');
  // 2026-02-31 のような無い日付を通さない
  const parsed = new Date(`${v}T00:00:00Z`);
  if (Number.isNaN(parsed.getTime()) || parsed.toISOString().slice(0, 10) !== v) throw new Reject('run_date');
  return v;
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function dealIds(body: Body): string[] {
  const v = body.deals_ref ?? [];
  if (!Array.isArray(v) || v.length > 100 || !v.every((x) => typeof x === 'string' && UUID.test(x))) {
    throw new Reject('deals_ref');
  }
  return v as string[];
}

const OWNERS = ['hawk', 'banto', 'orca', 'matsuno'] as const;
const COUNTS = ['targets', 'passed', 'held', 'imported', 'inserted', 'updated', 'import_failed', 'b_lane'] as const;

const FIELDS: Record<Op, readonly string[]> = {
  claim_take: ['run_id', 'planned_owner', 'ttl_minutes', 'is_test'],
  claim_release: ['run_id'],
  run_insert: [
    'run_id', 'run_date', 'result', 'claim_id', 'planned_owner', 'trigger', ...COUNTS,
    'final_status', 'reason', 'deals_ref', 'evidence', 'ingest_state', 'is_test', 'started_at', 'finished_at',
  ],
};

/** 本文 → RPC の引数。呼び手・source・日付など、呼び手に選ばせないものはここで固定する。 */
export function rpcParams(op: Op, body: Body, actor: Actor, now: Date): Record<string, unknown> {
  const unknown = Object.keys(body).find((k) => k !== 'op' && !FIELDS[op].includes(k));
  if (unknown !== undefined) throw new Reject(unknown.slice(0, 40));

  if (op === 'claim_release') return { p_agent: actor, p_run_id: runId(body, actor) };

  if (op === 'claim_take') {
    // 取れるのは今日（JST）の main だけ。他者の期限切れの引継ぎ（takeover / manual）はこの口からできない
    return {
      p_agent: actor,
      p_claim_date: jstDate(now),
      p_slot: 'main',
      p_planned_owner: optionalOneOf(body, 'planned_owner', OWNERS),
      p_run_id: runId(body, actor),
      p_ttl_minutes: intIn(body, 'ttl_minutes', 1, 1440, 360),
      p_reason: 'planned',
      p_source: `gate_${actor}`,
      p_is_test: flag(body, 'is_test'),
    };
  }

  const claimId = body.claim_id == null ? null : intIn(body, 'claim_id', 1, Number.MAX_SAFE_INTEGER, 0);
  const params: Record<string, unknown> = {
    p_agent: actor,
    p_run_id: runId(body, actor),
    p_run_date: runDate(body, now),
    p_result: oneOf(body, 'result', ['success', 'partial', 'failed']),
    p_claim_id: claimId,
    p_planned_owner: optionalOneOf(body, 'planned_owner', OWNERS),
    p_holder: claimId === null ? null : actor,
    p_is_proxy: false,
    p_trigger: optionalOneOf(body, 'trigger', ['manual', 'schedule', 'stop_notice']),
    p_final_status: code(body, 'final_status'),
    p_mode: 'apply',
    p_reason: code(body, 'reason'),
    p_deals_ref: dealIds(body),
    p_evidence: optionalOneOf(body, 'evidence', ['grok_mail', 'public_web']),
    // ingested（deals への反映の確認）は大佐側がするので、呼び手は名乗れない
    p_ingest_state: oneOf(body, 'ingest_state', ['reported', 'not_found'], 'reported'),
    p_source: `gate_${actor}`,
    p_is_test: flag(body, 'is_test'),
    p_started_at: timestamp(body, 'started_at'),
    p_finished_at: timestamp(body, 'finished_at'),
    p_payload: {},
  };
  for (const name of COUNTS) params[`p_${name}`] = intIn(body, name, 0, 10_000, 0);
  return params;
}

export async function handle(req: Request, deps: GateDeps): Promise<Response> {
  if (req.method !== 'POST') return reply(405, { ok: false, kind: 'method_not_allowed' });

  // 鍵を先に見る（通らない人には本文の良し悪しも教えない）
  const actor = await actorOfKey(req.headers.get(KEY_HEADER) ?? '', deps.env);
  if (!actor) return reply(401, { ok: false, kind: 'unauthorized' });

  const text = await req.text();
  if (text.length > MAX_BODY_CHARS) return reply(413, { ok: false, kind: 'too_large' });
  let body: unknown;
  try {
    body = JSON.parse(text);
  } catch {
    return reply(400, { ok: false, kind: 'invalid_json' });
  }
  if (typeof body !== 'object' || body === null || Array.isArray(body)) {
    return reply(400, { ok: false, kind: 'invalid_json' });
  }

  const op = (body as Body).op;
  if (op !== 'claim_take' && op !== 'claim_release' && op !== 'run_insert') {
    return reply(400, { ok: false, kind: 'unknown_op' });
  }

  let params: Record<string, unknown>;
  try {
    params = rpcParams(op, body as Body, actor, deps.now?.() ?? new Date());
  } catch (e) {
    if (e instanceof Reject) return reply(400, { ok: false, kind: 'invalid_field', field: e.field });
    throw e;
  }

  try {
    const data = await deps.rpc(op, params);
    if (typeof data !== 'object' || data === null || Array.isArray(data)) throw new Error('unexpected_response');
    // 「他の人が持っている」なども 200。呼び手は ok を見る
    return reply(200, { ...(data as Record<string, unknown>), actor });
  } catch {
    return reply(502, { ok: false, kind: 'db_error' }); // 中身（接続先・鍵）は返さない
  }
}
