import { loanConsultHandlers } from "@/lib/reLoanConsultsRoute";

/** 案件ごとの融資の打診・調整の記録 */
export const { GET, POST, PATCH } = loanConsultHandlers("deal_id");
