import RealEstateLaneNav from "@/components/RealEstateLaneNav";
import PageSkeleton, {
  Lines,
  SkeletonCard,
  SkeletonTable,
} from "@/components/PageSkeleton";

export default function Loading() {
  return (
    <PageSkeleton active="/realestate">
      <RealEstateLaneNav active="c" />
      <p className="page-kicker">③-C · 保有物件</p>
      <h1>物件マスタ</h1>
      <div className="sub">
        <Lines n={2} />
      </div>
      <SkeletonCard lines={4}>
        <SkeletonTable rows={6} cols={4} />
      </SkeletonCard>
      <SkeletonCard lines={2}>
        <SkeletonTable rows={6} cols={4} />
      </SkeletonCard>
      <SkeletonCard>
        <SkeletonTable rows={5} cols={3} />
      </SkeletonCard>
    </PageSkeleton>
  );
}
