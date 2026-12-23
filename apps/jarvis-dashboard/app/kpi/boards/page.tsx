import { redirect } from "next/navigation";

/** 前の道（/kpi/boards）。ボードは /kpi が入口になったので、そちらへ送る */
export default async function KpiBoardsOldPath({ searchParams }: { searchParams: Promise<{ b?: string }> }) {
  const sp = await searchParams;
  redirect(sp.b ? `/kpi?b=${encodeURIComponent(sp.b)}` : "/kpi");
}
