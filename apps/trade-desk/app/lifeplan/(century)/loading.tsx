import LifeplanSheetsNav from "@/components/LifeplanSheetsNav";
import PageSkeleton, {
  Bar,
  Lines,
  SkeletonCard,
  SkeletonChart,
  SkeletonPills,
  SkeletonTable,
} from "@/components/PageSkeleton";
import { CENTURY_PAGE_TITLE } from "@/lib/centuryPlan";

export default function Loading() {
  return (
    <PageSkeleton active="/lifeplan">
      <LifeplanSheetsNav current="century" />
      <h1>{CENTURY_PAGE_TITLE}</h1>
      <div className="sub">
        <Lines n={2} />
      </div>
      <div className="grid" style={{ marginBottom: 16 }}>
        <SkeletonCard lines={2}>
          <Bar w="75%" h={24} style={{ marginTop: 16 }} />
        </SkeletonCard>
        <SkeletonCard>
          <SkeletonChart />
        </SkeletonCard>
      </div>
      <SkeletonPills widths={[72, 128, 104, 112]} style={{ marginBottom: 14 }} />
      <div className="card">
        <SkeletonTable rows={10} cols={4} />
      </div>
    </PageSkeleton>
  );
}
