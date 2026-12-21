import { Suspense } from "react";
import HomeLoopwareBand from "./HomeLoopwareBand";
import HomePinBanner from "./HomePinBanner";
import HomeNowCard from "./HomeNowCard";
import { loadTodayQueue } from "./HomeTodayQueue";

/**
 * ホーム最上段の2帯。普段は「判断待ち」→「今やること」（運用のお知らせは今やることのカードの中）。
 * 締切が迫った本人の作業がある時だけ「今やること」を上にする。
 */
export default async function HomeFocus() {
  const { items, urgentCount, capped, failed } = await loadTodayQueue();

  const now = (
    <div key="now" className="home-section" data-section="today_queue">
      <HomeNowCard
        // 中身が変わったら1件目から出し直す
        key={items.map((i) => i.key).join("|")}
        items={items}
        capped={capped}
        failed={failed}
        notices={
          <Suspense fallback={null}>
            <HomePinBanner />
          </Suspense>
        }
      />
    </div>
  );
  const judge = (
    <div key="judge" className="home-section" data-section="loopware">
      <Suspense fallback={null}>
        <HomeLoopwareBand />
      </Suspense>
    </div>
  );

  return <>{urgentCount > 0 ? [now, judge] : [judge, now]}</>;
}
