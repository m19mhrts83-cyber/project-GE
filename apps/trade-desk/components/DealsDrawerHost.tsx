"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import DealDetailDrawer from "@/components/DealDetailDrawer";
import type { StarRow } from "@/lib/hoshitoriSummary";
import type { TagView } from "@/lib/propertyNumberTags";

export default function DealsDrawerHost({
  dealId,
  hoshitori,
  numbers,
}: {
  dealId: string | null;
  /** 物件の番号の札（サーバーで作った物） */
  numbers?: TagView | null;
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
      numbers={numbers}
      onClose={() => {
        const sp = new URLSearchParams(searchParams.toString());
        sp.delete("deal");
        const q = sp.toString();
        router.push(q ? `${pathname}?${q}` : pathname);
      }}
    />
  );
}
