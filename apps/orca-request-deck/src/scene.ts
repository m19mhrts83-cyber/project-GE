// 場面（時間帯）を選ぶ・まとめ押しを確かめる。panel と worker の両方が使う（純関数・テストしやすく）。
import type { Deck, DeckMacro, DeckScene } from 'orca'

/** 古い deck.json（scenes が無い）の時の既定。書き出しの SCENES と同じ。 */
export const DEFAULT_SCENES: DeckScene[] = [
  { id: 'morning', label: '朝', hours: [5, 10], tab: 'buy', status: ['red_streak', 'schedule_stopped', 'owner_turn'], macros: ['morning_round'] },
  { id: 'desk', label: '机', hours: [10, 18], tab: 'buy', status: ['owner_turn', 'schedule_stopped', 'red_streak'], macros: ['deal_round'] },
  { id: 'night', label: '夜', hours: [18, 5], tab: 'team', status: ['owner_turn', 'red_streak', 'schedule_stopped'], macros: ['night_round'] }
]

export function scenesOf(deck: Deck | null): DeckScene[] {
  return deck?.scenes && deck.scenes.length > 0 ? deck.scenes : DEFAULT_SCENES
}

function inHours(hour: number, [start, end]: [number, number]): boolean {
  return start <= end ? hour >= start && hour < end : hour >= start || hour < end
}

/** 時刻（0〜23時）から場面。どれにも当たらない時は最初の場面。 */
export function sceneForHour(scenes: DeckScene[], hour: number): DeckScene {
  return scenes.find((s) => inHours(hour, s.hours)) ?? scenes[0]
}

/** 選んだ場面（'auto' は時刻で）。 */
export function pickScene(scenes: DeckScene[], choice: string, hour: number): DeckScene {
  return (choice !== 'auto' && scenes.find((s) => s.id === choice)) || sceneForHour(scenes, hour)
}

/** 決まり: 承認・送信・削除・お金に関わる物は1押しにしない。書き出しの MACRO_FORBIDDEN と同じ語。 */
export const MACRO_FORBIDDEN = ['承認', '送信', '送る', '削除', '消す', '振込', '振り込', '送金', '支払', '決済', '入金', '出金', '購入', 'お金']
const FORBIDDEN_TABS = ['money']
const MAX_STEPS = 4

/** 1押しにしてはいけない理由。良ければ null。 */
export function macroRefused(m: DeckMacro): string | null {
  const steps = Array.isArray(m.steps) ? m.steps : []
  const text = [m.label, m.note ?? '', ...steps.map((s) => ('open' in s ? s.open : 'tab' in s ? s.tab : ''))].join(' ')
  const hit = MACRO_FORBIDDEN.find((w) => text.includes(w))
  if (hit) return `「${hit}」を含む`
  if (steps.length === 0 || steps.length > MAX_STEPS) return '手順の数が合わない'
  for (const s of steps) {
    const keys = Object.keys(s)
    if (keys.length !== 1 || !['open', 'tab'].includes(keys[0])) return '開く・タブ以外の手順'
    if ('tab' in s && FORBIDDEN_TABS.includes(s.tab)) return 'お金のタブ'
  }
  return null
}
