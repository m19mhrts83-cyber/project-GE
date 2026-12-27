import { handleJugemuReadMcp } from "@/lib/jugemuReadMcp";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const maxDuration = 30;

type Context = { params: Promise<{ project: string }> };

/** ジュゲムの読むだけの MCP（Bearer）。中身と決まりは lib/jugemuReadMcp.ts と docs の 82_ */
const handle = async (request: Request, { params }: Context) => handleJugemuReadMcp(request, (await params).project);
export { handle as GET, handle as POST };
