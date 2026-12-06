/**
 * 社員ページの型で使う線の絵（2026-12-06）。絵文字は端末ごとに形が変わるので、ここは SVG に統一する。
 * 色は currentColor（置いた場所の文字色に乗る）。
 */
import type { ReactNode } from "react";

export type IconName =
  | "clock"
  | "eye"
  | "megaphone"
  | "decide"
  | "human"
  | "ai"
  | "prog"
  | "ext"
  | "unk"
  | "play"
  | "stop"
  | "next"
  | "retry"
  | "nextrun"
  | "copy"
  | "data"
  | "pause"
  | "prev"
  | "skip"
  | "bolt"
  | "replay";

const PATHS: Record<IconName, ReactNode> = {
  clock: (
    <>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M12 7.5V12l3 2" />
    </>
  ),
  eye: (
    <>
      <path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12Z" />
      <circle cx="12" cy="12" r="2.8" />
    </>
  ),
  megaphone: (
    <>
      <path d="M4 10v4h3l8 4V6l-8 4H4Z" />
      <path d="M18.5 9.5a3.5 3.5 0 0 1 0 5M7.5 14.5l1 4.5" />
    </>
  ),
  decide: (
    <>
      <path d="M12 3 21 12 12 21 3 12Z" />
      <path d="m8.5 12 2.5 2.5 4.5-5" />
    </>
  ),
  human: (
    <>
      <circle cx="12" cy="8" r="3.5" />
      <path d="M5 20c.6-3.8 3.4-6 7-6s6.400 2.200 7 6" />
    </>
  ),
  ai: (
    <>
      <rect x="5" y="8" width="14" height="10" rx="3" />
      <path d="M12 8V4.500M9.500 13h.01M14.500 13h.01M2.500 12.500v2M21.500 12.500v2" />
    </>
  ),
  prog: (
    <>
      <circle cx="12" cy="12" r="3" />
      <path d="M12 3v3M12 18v3M3 12h3M18 12h3M5.600 5.600l2.200 2.200M16.200 16.200l2.200 2.200M18.400 5.600l-2.200 2.200M7.800 16.200l-2.200 2.200" />
    </>
  ),
  ext: (
    <>
      <circle cx="12" cy="12" r="8.500" />
      <path d="M3.500 12h17M12 3.500c2.500 2.300 3.800 5.100 3.800 8.500s-1.300 6.200-3.800 8.500c-2.500-2.300-3.800-5.100-3.800-8.500S9.500 5.800 12 3.500Z" />
    </>
  ),
  unk: (
    <>
      <circle cx="12" cy="12" r="8.500" strokeDasharray="3 3" />
      <path d="M9.800 9.500a2.300 2.300 0 1 1 3.300 2.100c-.7.400-1.100.9-1.100 1.700M12 16.500h.01" />
    </>
  ),
  play: <path d="M8 5.500v13l10.500-6.500L8 5.500Z" />,
  stop: <rect x="6.500" y="6.500" width="11" height="11" rx="2" />,
  next: <path d="M5 12h13M13 7l5 5-5 5" />,
  retry: <path d="M9 14 4.500 9.500 9 5M5 9.500h9a5.500 5.500 0 0 1 0 11h-3" />,
  nextrun: <path d="M4 17c5 0 7-3 9-6s4-5 7-5M16 6h4v4" />,
  pause: <path d="M8.5 5.5v13M15.5 5.5v13" />,
  prev: <path d="M17.5 6v12L8 12l9.5-6ZM6 6v12" />,
  skip: <path d="M6.5 6v12L16 12 6.500 6ZM18 6v12" />,
  bolt: <path d="M13 3 5 13.500h5.500L9.500 21l8.500-11h-5.500L13 3Z" />,
  replay: <path d="M5 12a7 7 0 1 0 2.200-5.100M5 4.500V8h3.500" />,
  copy: (
    <>
      <rect x="8.500" y="8.500" width="11" height="11" rx="2" />
      <path d="M5.500 15.500h-1v-10a1 1 0 0 1 1-1h10v1" />
    </>
  ),
  data: (
    <>
      <path d="M8.500 4.500c-2 0-2.500 1-2.500 2.500v2.500c0 1.300-.700 2.500-2 2.500 1.300 0 2 1.200 2 2.500V17c0 1.500.500 2.500 2.500 2.500M15.500 4.500c2 0 2.500 1 2.500 2.500v2.500c0 1.300.700 2.500 2 2.500-1.300 0-2 1.200-2 2.500V17c0 1.500-.500 2.500-2.500 2.500" />
    </>
  ),
};

export default function Icon({ name, size = 18, title }: { name: IconName; size?: number; title?: string }) {
  return (
    <svg
      className="ap-ico"
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      role={title ? "img" : undefined}
      aria-label={title}
      aria-hidden={title ? undefined : true}
      focusable="false"
    >
      {PATHS[name]}
    </svg>
  );
}

/** 主体（人・AI・プログラム・外部サービス・未確認）の絵 */
export const ACTOR_ICON_NAME: Record<string, IconName> = {
  人: "human",
  AI: "ai",
  プログラム: "prog",
  外部サービス: "ext",
  未確認: "unk",
};
