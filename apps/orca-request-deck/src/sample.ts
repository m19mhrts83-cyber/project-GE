// check・shot・テスト用のダミー。実の物件名・人名・金額は入れない（公開リポ）。
import type { Deck } from 'orca'

const now = Date.UTC(2026, 0, 1, 0, 0, 0)
const min = 60 * 1000

export const sampleDeck: Deck = {
  version: 1,
  generated_at: '2026-01-01T09:00:00+09:00',
  generated_at_ms: now,
  categories: [
    { id: 'buy', label: '物件探し' },
    { id: 'ops', label: '運営' },
    { id: 'money', label: 'お金' },
    { id: 'team', label: 'AIチーム' }
  ],
  sources: { bots: { count: 4 }, items: { ok: true, count: 6 }, deals: { ok: true, count: 4 } },
  counts: {
    owner_turn: 3,
    by_category: {
      buy: { total: 6, owner_turn: 2 },
      ops: { total: 1, owner_turn: 0 },
      money: { total: 1, owner_turn: 1 },
      team: { total: 2, owner_turn: 0 }
    }
  },
  keys: [
    { key: 'deal:sample-a', kind: 'deal', category: 'buy', title: 'サンプル物件A（ダミー）', short: 'サンプル物件A', stage: '返事あり', next: 'owner', updated_at: now - 5 * min, url: 'https://jarvis-trade-desk.vercel.app/realestate/deals?deal=sample-a' },
    { key: 'item:101', kind: 'item', number: 101, category: 'buy', title: '買付の条件を決める（ダミー）', short: '買付の条件を決める', stage: '松野さんの番', next: 'owner', bot_code: '004', bot_name: '004 サンプル', updated_at: now - 20 * min, url: 'orca://bot/sample-bot-004?botItem=101' },
    { key: 'deal:sample-b', kind: 'deal', category: 'buy', title: 'サンプル物件B（ダミー）', short: 'サンプル物件B', stage: '調べ中', next: 'ai', updated_at: now - 30 * min, url: 'https://jarvis-trade-desk.vercel.app/realestate/deals?deal=sample-b' },
    { key: 'item:102', kind: 'item', number: 102, category: 'buy', title: '新着を毎日ふるう（ダミー）', short: '新着を毎日ふるう', stage: 'AI作業中', next: 'ai', bot_code: '500', bot_name: '500 サンプル', updated_at: now - 40 * min, url: 'orca://bot/sample-bot-500?botItem=102' },
    { key: 'deal:sample-c', kind: 'deal', category: 'buy', title: 'サンプル物件C（ダミー）', short: 'サンプル物件C', stage: '問い合わせ中', next: 'other', updated_at: now - 90 * min, url: 'https://jarvis-trade-desk.vercel.app/realestate/deals?deal=sample-c' },
    { key: 'deal:sample-d', kind: 'deal', category: 'buy', title: 'サンプル物件D（ダミー）', short: 'サンプル物件D', stage: '候補', next: 'later', updated_at: now - 120 * min, url: 'https://jarvis-trade-desk.vercel.app/realestate/deals?deal=sample-d' },
    { key: 'item:103', kind: 'item', number: 103, category: 'ops', title: '修繕の見積りを比べる（ダミー）', short: '修繕の見積りを比べる', stage: '相手待ち', next: 'other', bot_code: '005', bot_name: '005 サンプル', updated_at: now - 60 * min, url: 'orca://bot/sample-bot-005?botItem=103' },
    { key: 'item:104', kind: 'item', number: 104, category: 'money', title: '融資の資料をそろえる（ダミー）', short: '融資の資料をそろえる', stage: '松野さんの番', next: 'owner', bot_code: '600', bot_name: '600 サンプル', updated_at: now - 10 * min, url: 'orca://bot/sample-bot-600?botItem=104' },
    { key: 'item:105', kind: 'item', number: 105, category: 'team', title: '依頼デッキを作る（ダミー）', short: '依頼デッキを作る', stage: 'AI作業中', next: 'ai', bot_code: '000', bot_name: '000 サンプル', updated_at: now - 3 * min, url: 'orca://bot/sample-bot-000?botItem=105' },
    { key: 'item:106', kind: 'item', number: 106, category: 'team', title: '週1レビューの段取り（ダミー）', short: '週1レビューの段取り', stage: '予定', next: 'later', bot_code: '300', bot_name: '300 サンプル', updated_at: now - 300 * min, url: 'orca://bot/sample-bot-300?botItem=106' }
  ]
}
