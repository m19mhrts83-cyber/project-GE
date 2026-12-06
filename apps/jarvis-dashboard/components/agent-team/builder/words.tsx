"use client";

import { createContext, useContext, type ReactNode } from "react";

/**
 * 社員ビルダーの部品に出る「この家の呼び名」（2026-12-06）。
 * 既定はこの家の言葉（本番のダッシュボードは何もしなくてよい）。デモ・配る入れ物は layout で一般の言葉を渡す。
 */
export type BuilderWords = {
  /** 直す依頼を頼む相手 */
  fixWho: string;
  /** 頼む場所 */
  fixWhere: string;
  /** 点検を頼む別の AI の例 */
  reviewer: string;
  /** 室の台帳を作り直す頻度 */
  rebuild: string;
  /** 社員ページから室の台帳へのリンクを出すか */
  ledger: boolean;
};

export const HOUSE_WORDS: BuilderWords = {
  fixWho: "大佐",
  fixWhere: "Orca のチャットか Slack #ai-hub",
  reviewer: "チャッピー",
  rebuild: "毎週土曜に自動で",
  ledger: true,
};

const Ctx = createContext<BuilderWords>(HOUSE_WORDS);

export function BuilderWordsProvider({ words, children }: { words: BuilderWords; children: ReactNode }) {
  return <Ctx.Provider value={words}>{children}</Ctx.Provider>;
}

export function useBuilderWords(): BuilderWords {
  return useContext(Ctx);
}
