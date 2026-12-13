// 依頼デッキの worker。~/.jarvis_state/request_deck/deck.json を読むだけ（書き込み・送信はしない）。
// deck.json は Mac の launchd（scripts/request_deck_export.py）が5分おきに書く。
// - deck.get: 読み直して答える
// - deck.open: キーの画面を開く（URL は deck.json から引き、許した形だけ `open` に渡す）
// - 30秒おきにファイルの更新を見て、変わったら開いている欄へ知らせ、状態欄「松野さんの番 N」を直す
import { execFile } from 'node:child_process'
import { readFile, stat } from 'node:fs/promises'
import { homedir } from 'node:os'
import { join } from 'node:path'
import type { Deck, DeckView } from 'orca'
import type { OrcaWorkerApi } from 'orca/worker'

/** storage にこのキーがあれば、ファイルの代わりにそれを出す（check・shot のダミー用）。 */
export const SAMPLE_KEY = 'sampleDeck'
const STATUS_ITEM = 'owner-turn'
const POLL_MS = 30 * 1000
const STALE_MS = 15 * 60 * 1000
/** 開いてよい URL の頭。これ以外は開かない。 */
const ALLOWED_PREFIXES = ['orca://bot/', 'https://jarvis-trade-desk.vercel.app/']

export function deckPath(): string {
  return process.env.REQUEST_DECK_PATH || join(homedir(), '.jarvis_state', 'request_deck', 'deck.json')
}

type Opener = (url: string) => Promise<void>
const macOpen: Opener = (url) =>
  new Promise((resolve, reject) => {
    execFile('/usr/bin/open', [url], (error) => (error ? reject(error) : resolve()))
  })
let opener: Opener = macOpen
/** テスト用: 本当に開かずに記録する。 */
export function setOpenerForTest(fn: Opener | null): void {
  opener = fn ?? macOpen
}

export function isAllowedUrl(url: string): boolean {
  return ALLOWED_PREFIXES.some((p) => url.startsWith(p)) && !/[\s"'`<>]/.test(url)
}

function isDeck(value: unknown): value is Deck {
  const d = value as Deck
  return !!d && typeof d === 'object' && Array.isArray(d.keys) && Array.isArray(d.categories) && !!d.counts
}

let last: DeckView = { deck: null, error: null, stale: false, sample: false }
let lastMtime = -1
let timer: ReturnType<typeof setInterval> | null = null

async function load(orca: OrcaWorkerApi): Promise<DeckView> {
  const sample = await orca.storage.get(SAMPLE_KEY).catch(() => null)
  if (isDeck(sample)) {
    last = { deck: sample, error: null, stale: false, sample: true }
    return last
  }
  try {
    const text = await readFile(deckPath(), 'utf8')
    const parsed: unknown = JSON.parse(text)
    if (!isDeck(parsed)) throw new Error('deck.json の形が違う')
    const age = Date.now() - (parsed.generated_at_ms || 0)
    last = { deck: parsed, error: null, stale: age > STALE_MS, sample: false }
  } catch (error) {
    const code = (error as NodeJS.ErrnoException).code
    const why =
      code === 'ENOENT'
        ? 'deck.json がまだありません（launchd の書き出しを入れてください）'
        : `deck.json を読めません: ${(error as Error).message}`
    // 前に読めた物は残し、理由だけ出す（空に見せない）
    last = { deck: last.deck, error: why, stale: true, sample: false }
  }
  return last
}

async function updateStatusBar(orca: OrcaWorkerApi, view: DeckView): Promise<void> {
  const n = view.deck?.counts.owner_turn
  const text = view.deck ? `松野さんの番 ${n}` : '松野さんの番 -'
  const tone = !view.deck || view.error ? 'neutral' : n && n > 0 ? 'warning' : 'success'
  const tooltip = view.error
    ? `依頼デッキ: ${view.error}`
    : view.stale
      ? '依頼デッキ: 書き出しが15分以上止まっています'
      : '依頼デッキ: 右の欄で開く'
  try {
    await orca.host.call('statusBar.update', { id: STATUS_ITEM, text, tone, tooltip })
  } catch (error) {
    orca.log(`statusBar.update failed: ${(error as Error).message}`)
  }
}

async function poll(orca: OrcaWorkerApi): Promise<void> {
  let mtime = 0
  try {
    mtime = (await stat(deckPath())).mtimeMs
  } catch {
    mtime = 0
  }
  if (mtime === lastMtime) return
  lastMtime = mtime
  const view = await load(orca)
  orca.panels.post('deck.changed', view)
  await updateStatusBar(orca, view)
}

export default async function activate(orca: OrcaWorkerApi): Promise<void> {
  orca.panels.handle('deck.get', async () => {
    const view = await load(orca)
    void updateStatusBar(orca, view)
    return view
  })

  orca.panels.handle('deck.open', async ({ key }) => {
    const found = last.deck?.keys.find((k) => k.key === key) ?? (await load(orca)).deck?.keys.find((k) => k.key === key)
    if (!found) throw Object.assign(new Error(`no key: ${key}`), { code: 'invalid_params' })
    if (!isAllowedUrl(found.url)) throw Object.assign(new Error('この URL は開けません'), { code: 'not_permitted' })
    if (last.sample) return { opened: false }
    await opener(found.url)
    return { opened: true }
  })

  await poll(orca)
  timer = setInterval(() => void poll(orca), POLL_MS)
}

export function deactivate(): void {
  if (timer) clearInterval(timer)
  timer = null
  lastMtime = -1
  last = { deck: null, error: null, stale: false, sample: false }
}
