import PageSkeleton, {
  Lines,
  SkeletonCard,
  SkeletonPills,
  SkeletonTable,
} from "@/components/PageSkeleton";

/* 表示の切り替え（?view=）は分からないので、共通の上部と既定の「MQ会計表」に合わせる */
export default function Loading() {
  return (
    <PageSkeleton active="/mq">
      <p className="page-kicker">③ 事業 · MQ</p>
      <h1>MQ会計評価</h1>
      <div className="sub">
        <Lines n={2} />
      </div>
      <SkeletonPills widths={[104, 96, 104, 64, 64]} />
      <SkeletonCard lines={2} style={{ marginTop: 12 }} />
      <SkeletonCard style={{ marginTop: 12 }}>
        {[0, 1, 2, 3].map((i) => (
          <SkeletonPills
            key={i}
            widths={[88, 88, 64]}
            style={{ marginTop: 10 }}
          />
        ))}
      </SkeletonCard>
      <div className="mq-dual" style={{ marginTop: 12 }}>
        {[0, 1].map((i) => (
          <SkeletonCard key={i}>
            <SkeletonTable rows={6} cols={2} />
          </SkeletonCard>
        ))}
      </div>
    </PageSkeleton>
  );
}
