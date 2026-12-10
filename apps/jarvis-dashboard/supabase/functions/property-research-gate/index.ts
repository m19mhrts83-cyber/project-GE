// Edge Function の入口。判定は handler.ts。Deploy with --no-verify-jwt（鍵は x-gate-key で自分で確かめる）。
// secrets: PROPERTY_GATE_KEY_HAWK / PROPERTY_GATE_KEY_BANTO
import { handle, type Op } from './handler.ts';

declare const Deno: {
  env: { get(name: string): string | undefined };
  serve(handler: (req: Request) => Promise<Response>): unknown;
};

/** 関数の中だけで使う管理用の鍵。新しい形式（SUPABASE_SECRET_KEYS）があればそちら。 */
function serviceKey(): string {
  try {
    const key = JSON.parse(Deno.env.get('SUPABASE_SECRET_KEYS') ?? '{}').default;
    if (typeof key === 'string' && key) return key;
  } catch {
    // 古い形式を使う
  }
  return Deno.env.get('SUPABASE_SERVICE_ROLE_KEY') ?? '';
}

async function rpc(op: Op, params: Record<string, unknown>): Promise<unknown> {
  const key = serviceKey();
  const headers: Record<string, string> = { apikey: key, 'Content-Type': 'application/json' };
  if (key.startsWith('eyJ')) headers.Authorization = `Bearer ${key}`; // 古い JWT 形式の鍵だけ
  const res = await fetch(`${Deno.env.get('SUPABASE_URL')}/rest/v1/rpc/${op}`, {
    method: 'POST',
    headers,
    body: JSON.stringify(params),
    signal: AbortSignal.timeout(15_000),
  });
  if (!res.ok) {
    console.error(`rpc ${op} failed: HTTP ${res.status}`);
    throw new Error('rpc_failed');
  }
  return await res.json();
}

Deno.serve((req) => handle(req, { env: (name) => Deno.env.get(name), rpc }));
