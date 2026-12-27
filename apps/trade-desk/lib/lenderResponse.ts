export async function jsonResponse(r: Response) {
    if (r.redirected && new URL(r.url).pathname.startsWith("/login") || r.status === 401 || r.status === 405 || r.headers.get("content-type")?.includes("text/html")) throw new Error("ログインが必要です");
    if (!r.ok) { const p = await r.json().catch(() => ({})); throw new Error(p.error || "取得・保存できませんでした"); }
    return r.json();
  }
