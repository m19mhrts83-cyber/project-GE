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

  /** 状態キー（アイテム519）: 押す前に色と数で状態が分かる。数は書き出しがすでにある記録から取る。 */
  export type DeckStatus = {
    key: string
    id: string
    label: string
    /** 読めない時は null（0 と見せない）。 */
    value: number | null
    unit?: string
    detail?: string
    /** danger＝1以上（赤）・success＝0・neutral＝読めない／古い。 */
    tone: Tone
    url: string | null
    at_ms?: number
    old?: boolean
    error?: string
  }

  /** 場面（時間帯）。hours は [始め, 終わり) の時。終わり < 始め は日をまたぐ。 */
  export type DeckScene = { id: string; label: string; hours: [number, number]; tab: string; status: string[]; macros: string[] }

  /** まとめ押しの1手。画面を開くか、欄のタブを替えるだけ。 */
  export type DeckMacroStep = { open: string } | { tab: string }

  /** まとめ押し: 1押しで手順を順に。承認・送信・削除・お金に関わる物は入れない（worker でも確かめる）。 */
  export type DeckMacro = { key: string; id: string; label: string; note?: string; steps: DeckMacroStep[] }

  export type DeckUsage = { presses: number; candidates: { keys: string[]; labels: string[]; days: number }[] }

  export type Deck = {
    version: number
    generated_at: string
    generated_at_ms: number
    categories: DeckCategory[]
    sources: Record<string, DeckSource>
    counts: { owner_turn: number; by_category: Record<string, { total: number; owner_turn: number }> }
    keys: DeckKey[]
    /** 以下はアイテム519で足した。古い deck.json には無い。 */
    status?: DeckStatus[]
    scenes?: DeckScene[]
    macros?: DeckMacro[]
    usage?: DeckUsage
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
    /** まとめ押し。開いた数と、最後に替えるタブを返す（タブは panel が替える）。 */
    'deck.macro': { input: { id: string }; output: { opened: number; tab: string | null } }
  }
  interface PluginPanelEvents {
    /** deck.json が書き換わった時、開いている欄へ。 */
    'deck.changed': DeckView
  }
}
