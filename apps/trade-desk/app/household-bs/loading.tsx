import PageSkeleton, {
  Lines,
  SkeletonCard,
  SkeletonChart,
  SkeletonStats,
  SkeletonTable,
} from "@/components/PageSkeleton";

export default function Loading() {
  return (
    <PageSkeleton active="/household-bs">
      <p className="page-kicker">① · 家計B/S（キヨサキ4象限）</p>
      <h1>家計B/S</h1>
      <div className="sub">
        <Lines n={2} />
      </div>
      <SkeletonCard lines={2} />
      <SkeletonStats />
      <SkeletonStats />
      {[0, 1].map((i) => (
        <SkeletonCard key={i} style={{ marginTop: 12 }}>
          <SkeletonChart height={180} />
        </SkeletonCard>
      ))}
      <div className="mq-dual" style={{ marginTop: 12 }}>
        {[0, 1].map((i) => (
          <SkeletonCard key={i}>
            <SkeletonTable rows={5} cols={1} />
          </SkeletonCard>
        ))}
      </div>
    </PageSkeleton>
  );
}
