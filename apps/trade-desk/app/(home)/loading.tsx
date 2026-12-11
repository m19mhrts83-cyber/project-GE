import PageSkeleton, {
  Bar,
  Lines,
  SkeletonCard,
} from "@/components/PageSkeleton";

export default function Loading() {
  return (
    <PageSkeleton active="/">
      <p className="page-kicker">HOME · HQ</p>
      <h1 className="hq-title">今週の暮らしと資産</h1>
      <div className="sub">
        <Lines n={2} />
      </div>
      <SkeletonCard lines={1} />
      <SkeletonCard style={{ marginTop: 12 }} />
      <SkeletonCard lines={4} style={{ marginTop: 12 }} />
      <Bar w={120} h={18} style={{ margin: "20px 0 16px" }} />
      <div className="grid">
        {[0, 1, 2].map((i) => (
          <SkeletonCard key={i} lines={7} />
        ))}
        <SkeletonCard lines={2} />
      </div>
      <Bar w={160} h={18} style={{ margin: "32px 0 16px" }} />
      <div className="grid">
        <SkeletonCard lines={3} />
        <SkeletonCard lines={3} />
      </div>
    </PageSkeleton>
  );
}
