import { handleAskLedgerMcp } from "@/lib/askLedgerMcp";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const maxDuration = 30;

/** 質問台帳の MCP（ジュゲムと、返却以外が使えるミス・レモン。Bearer）。中身と決まりは lib/askLedgerMcp.ts と docs の 80_ */
export const GET = (request: Request) => handleAskLedgerMcp(request);
export const POST = (request: Request) => handleAskLedgerMcp(request);
