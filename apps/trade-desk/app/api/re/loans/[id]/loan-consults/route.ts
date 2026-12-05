import { loanConsultHandlers } from "@/lib/reLoanConsultsRoute";

/** 借入ごと（借換えなど案件を持たない打診を含む）の記録 */
export const { GET, POST, PATCH } = loanConsultHandlers("loan_id");
