// The panel <-> worker contract, declared once: src/panel.tsx and src/worker.ts both read it.
// deck.json の形は scripts/request_deck_export.py が書く物と同じ（version 1）。
export {}

declare module 'orca' {
  /** 次の一手が誰か。owner＝松野さん（橙）・ai＝AI（青）・other＝相手待ち（灰）・later＝予定（灰）。 */
  export type DeckNext = 'owner' | 'ai' | 'other' | 'later'

  /** 1キー＝1アイテムか1物件。 */
  export type DeckKey = {
    key: string
    kind: 'item' | 'deal'
    category: string
    title: string
    short: string
    stage: string
    next: DeckNext
    updated_at: number
    url: string
    number?: number
    bot_code?: string | null
    bot_name?: string
    snoozed?: boolean
    /** 物件だけ: いまの段階になって何日か（stage_updated_at から）。無い物件は未設定。 */
    days_in_stage?: number
    /** 14日以上同じ段階（止まっている）。 */
    stale?: boolean
  }

  export type DeckCategory = { id: string; label: string }

  export type DeckSource = { ok?: boolean; count?: number; error?: string; skipped?: boolean; stale_kept?: number }

  export type Deck = {
    version: number
    generated_at: string
    generated_at_ms: number
    categories: DeckCategory[]
    sources: Record<string, DeckSource>
    counts: { owner_turn: number; by_category: Record<string, { total: number; owner_turn: number }> }
    keys: DeckKey[]
  }

  /** What the worker answers: the deck, or why it has none. */
  export type DeckView = {
    deck: Deck | null
    /** 読めなかった理由（ファイルが無い・JSON が壊れている）。 */
    error: string | null
    /** 書き出しから15分を過ぎていれば true（launchd が止まっている印）。 */
    stale: boolean
    /** check・shot 用のダミーを出している時 true。 */
    sample: boolean
  }

  interface PluginRequests {
    /** deck.json を読み直して答える。 */
    'deck.get': { output: DeckView }
    /** キーの画面を開く（URL は worker が deck.json から引く。panel から URL は渡さない）。 */
    'deck.open': { input: { key: string }; output: { opened: boolean } }
  }
  interface PluginPanelEvents {
    /** deck.json が書き換わった時、開いている欄へ。 */
    'deck.changed': DeckView
  }
}
