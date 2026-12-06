import { Suspense } from "react";
import DealsClient from "@/components/DealsClient";

export const metadata = { title: "物件｜ループウェア" };
export const dynamic = "force-dynamic";

export default function DealsPage() {
  return (
    <main>
      <Suspense>
        <DealsClient />
      </Suspense>
    </main>
  );
}
