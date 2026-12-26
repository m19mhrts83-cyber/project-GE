import PageSkeleton, {
  Bar,
  Lines,
  SkeletonCard,
} from "@/components/PageSkeleton";

/** 新しいホームの形（今月の要対応 → 資産の現在地 → その他）に合わせた骨組み */
export default function Loading() {
  return (
    <PageSkeleton active="/">
      <p className="page-kicker">HOME · HQ</p>
      <h1 className="hq-title">今週の暮らしと資産</h1>
      <div className="sub">
        <Lines n={1} />
      </div>
      <SkeletonCard lines={2} style={{ marginTop: 12 }} />
      <SkeletonCard lines={4} style={{ marginTop: 12 }} />
      <SkeletonCard lines={4} style={{ marginTop: 12 }} />
      <Bar w="100%" h={48} style={{ marginTop: 16, borderRadius: 10 }} />
    </PageSkeleton>
  );
}
