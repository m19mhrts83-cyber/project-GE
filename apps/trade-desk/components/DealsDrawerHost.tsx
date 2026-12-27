"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import DealDetailDrawer from "@/components/DealDetailDrawer";
import type { StarRow } from "@/lib/hoshitoriSummary";

export default function DealsDrawerHost({
  dealId,
  hoshitori,
}: {
  dealId: string | null;
  /** 星取1行（サーバーで組み立てた物。undefined＝読めなかった） */
  hoshitori?: StarRow | null;
}) {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();

  if (!dealId) return null;

  return (
    <DealDetailDrawer
      dealId={dealId}
      hoshitori={hoshitori}
      onClose={() => {
        const sp = new URLSearchParams(searchParams.toString());
        sp.delete("deal");
        const q = sp.toString();
        router.push(q ? `${pathname}?${q}` : pathname);
      }}
    />
  );
}
