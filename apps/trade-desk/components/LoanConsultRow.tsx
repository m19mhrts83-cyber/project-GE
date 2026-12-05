"use client";

import { useState } from "react";
import LoanConsultSection from "@/components/LoanConsultSection";

/**
 * 借入一覧の1本分の行と、開閉する打診の行。
 * count は画面を開いた時の件数（null は読めなかった）。
 */
export default function LoanConsultRow({
  loanId,
  count,
  colSpan,
  children,
}: {
  loanId: string;
  count: number | null;
  colSpan: number;
  children: React.ReactNode;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <tr>
        {children}
        <td>
          <button
            type="button"
            className="btn"
            style={{ fontSize: 12, padding: "4px 8px", whiteSpace: "nowrap" }}
            aria-expanded={open}
            onClick={() => setOpen(!open)}
          >
            {open ? "閉じる" : count == null ? "件数不明" : count > 0 ? `${count}件` : "＋ 追加"}
          </button>
        </td>
      </tr>
      {open ? (
        <tr>
          <td colSpan={colSpan}>
            <LoanConsultSection loanId={loanId} />
          </td>
        </tr>
      ) : null}
    </>
  );
}
