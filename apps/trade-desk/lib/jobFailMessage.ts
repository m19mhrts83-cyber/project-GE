/**
 * 失敗ジョブの error_text（ファイルパス・終了コード・stderr）を、
 * 「何が失敗し、次に何をするか」の短い日本語に直す。表示専用。
 * 元の文字列は「詳細を開く」側で見せる。
 */
export type JobFailKind =
  | "connect"
  | "auth"
  | "timeout"
  | "stale"
  | "not_allowed"
  | "unknown";

export type JobFailNext = "retry" | "settings" | "details";

export type JobFailMessage = {
  kind: JobFailKind;
  /** 短い日本語1行（パス・終了コードを含めない） */
  summary: string;
  /** 次の一手（短い日本語） */
  next: string;
  nextKind: JobFailNext;
};

export function classifyJobFail(errorText: string | null | undefined): JobFailKind {
  const t = (errorText || "").toLowerCase();
  if (!t) return "unknown";
  if (t.includes("stale_running_reaped")) return "stale";
  if (t.includes("job_type not allowed")) return "not_allowed";
  if (/timed? ?out|timeout|etimedout/.test(t)) return "timeout";
  if (
    /econnrefused|econnreset|enotfound|connection (refused|reset|error)|could not connect|network|name or service not known|nodename nor servname/.test(
      t
    )
  )
    return "connect";
  if (/401|403|unauthori[sz]ed|forbidden|invalid_grant|token|credential|permission denied/.test(t))
    return "auth";
  return "unknown";
}

/** jobLabel 例: 「第一問い合わせの送信」「処理」 */
export function describeJobFail(
  errorText: string | null | undefined,
  jobLabel = "処理"
): JobFailMessage {
  const kind = classifyJobFail(errorText);
  switch (kind) {
    case "connect":
      return {
        kind,
        summary: `${jobLabel}に失敗しました（接続できませんでした）`,
        next: "もう一度送る",
        nextKind: "retry",
      };
    case "timeout":
      return {
        kind,
        summary: `${jobLabel}に失敗しました（時間内に終わりませんでした）`,
        next: "もう一度送る",
        nextKind: "retry",
      };
    case "stale":
      return {
        kind,
        summary: `${jobLabel}が途中で止まりました（Mac が止まっていた可能性）`,
        next: "もう一度送る",
        nextKind: "retry",
      };
    case "auth":
      return {
        kind,
        summary: `${jobLabel}に失敗しました（ログイン・権限の確認が必要です）`,
        next: "設定を見る",
        nextKind: "settings",
      };
    case "not_allowed":
      return {
        kind,
        summary: `${jobLabel}は、この画面からは実行できない種類でした`,
        next: "設定を見る",
        nextKind: "settings",
      };
    default:
      return {
        kind,
        summary: `${jobLabel}が途中で止まりました`,
        next: "詳細を開く",
        nextKind: "details",
      };
  }
}
