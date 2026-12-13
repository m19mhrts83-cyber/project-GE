// 依頼デッキの欄。Stream Deck の見た目に寄せて、1キー＝1アイテムか1物件を格子に並べる。
// 色は「次の一手が誰か」: 橙＝松野さん・青＝AI・灰＝相手待ち／予定。押せばその画面を開く。
// deck.json を読むだけ（worker 経由）。書き込み・送信はしない。
import {
  atom,
  Badge,
  Box,
  Button,
  Callout,
  Collapsible,
  Grid,
  Heading,
  IconButton,
  plugin,
  read,
  RelativeTime,
  Row,
  set,
  Stack,
  Tab,
  Tabs,
  Text,
  type DeckKey,
  type DeckNext,
  type DeckView,
  type PanelContext,
  type Tone
} from 'orca'

const view = atom<DeckView | null>(null)
const failure = atom<string | null>(null)
const tab = atom('tab', 'buy', { persist: 'plugin' })

const TONE: Record<DeckNext, Tone> = { owner: 'warning', ai: 'accent', other: 'neutral', later: 'neutral' }
const GROUPS: { next: DeckNext; label: string; open: boolean }[] = [
  { next: 'owner', label: '松野さんの番', open: true },
  { next: 'ai', label: 'AI が進めている', open: true },
  { next: 'other', label: '相手待ち', open: false },
  { next: 'later', label: '予定', open: false }
]

async function refresh(): Promise<void> {
  try {
    set(view, await plugin.request('deck.get'))
    set(failure, null)
  } catch (error) {
    set(failure, `読み込めません: ${(error as Error).message}`)
  }
}

async function open(key: string): Promise<void> {
  try {
    await plugin.request('deck.open', { key })
    set(failure, null)
  } catch (error) {
    set(failure, `開けません: ${(error as Error).message}`)
  }
}

export function setup(ctx: PanelContext): void {
  ctx.subscriptions.push(plugin.on('deck.changed', (payload) => set(view, payload)))
  void refresh()
}

function meta(k: DeckKey): string {
  if (k.kind === 'deal') return typeof k.days_in_stage === 'number' ? `物件 · この段階で${k.days_in_stage}日` : '物件'
  return `#${k.number ?? ''}${k.bot_code ? ` · ${k.bot_code}` : ''}`
}

function DeckButton({ k }: { k: DeckKey }) {
  const tone = TONE[k.next]
  return (
    <Box key={k.key} border={tone} background={tone} radius="md" padding="xs" gap="xs" minHeight={78}>
      <Row justify="between" gap="xs">
        <Text size="xs" muted={!k.stale} tone={k.stale ? 'warning' : undefined} truncate>
          {meta(k)}
          {k.stale ? ' ⚠' : ''}
        </Text>
        <Badge tone={tone}>{k.stage}</Badge>
      </Row>
      <Button
        variant="ghost"
        size="sm"
        tone={tone}
        tooltip={k.title}
        onPress={() => open(k.key)}
      >
        {k.short}
      </Button>
    </Box>
  )
}

function Page({ keys }: { keys: DeckKey[] }) {
  if (keys.length === 0) return <Text muted>動いている物はありません。</Text>
  return (
    <Stack gap="sm">
      {GROUPS.map((g) => {
        const list = keys.filter((k) => k.next === g.next)
        if (list.length === 0) return null
        const grid = (
          <Grid minItemWidth="sm" gap="xs">
            {list.map((k) => (
              <DeckButton key={k.key} k={k} />
            ))}
          </Grid>
        )
        return g.open ? (
          <Stack key={g.next} gap="xs">
            <Text size="sm" weight="semibold" tone={TONE[g.next]}>
              {`${g.label} ${list.length}`}
            </Text>
            {grid}
          </Stack>
        ) : (
          <Collapsible key={g.next} title={`${g.label} ${list.length}`} defaultOpen={false}>
            {grid}
          </Collapsible>
        )
      })}
    </Stack>
  )
}

export default function Panel() {
  const v = read(view)
  const err = read(failure)
  const deck = v?.deck ?? null
  const ownerTurn = deck?.counts.owner_turn ?? 0
  return (
    <Stack gap="sm">
      <Row justify="between" align="center">
        <Heading>依頼デッキ</Heading>
        <Row gap="xs" align="center">
          <Badge tone={ownerTurn > 0 ? 'warning' : 'success'}>{`松野さんの番 ${deck ? ownerTurn : '-'}件`}</Badge>
          <IconButton icon="refresh" label="読み直す" variant="ghost" size="sm" onPress={refresh} />
        </Row>
      </Row>
      {deck ? (
        <Row gap="xs">
          <Text size="xs" muted>
            {`${v?.sample ? 'ダミー表示 · ' : ''}書き出し`}
          </Text>
          <RelativeTime at={deck.generated_at_ms} muted />
          <Text size="xs" muted>
            · 橙＝松野さん 青＝AI 灰＝相手待ち
          </Text>
        </Row>
      ) : null}
      {err ? <Callout tone="danger">{err}</Callout> : null}
      {v?.error ? <Callout tone="warning">{v.error}</Callout> : null}
      {deck && v?.stale && !v.error ? (
        <Callout tone="warning">書き出しが15分以上止まっています（launchd を確かめてください）。</Callout>
      ) : null}
      {deck
        ? Object.entries(deck.sources)
            .filter(([, s]) => s.ok === false && !s.skipped)
            .map(([name, s]) => (
              <Callout key={name} tone="warning">
                {`${name === 'deals' ? '物件' : 'アイテム'}を読めず、前回の ${s.stale_kept ?? 0} 件を出しています。`}
              </Callout>
            ))
        : null}
      {deck ? (
        <Tabs label="区分" value={read(tab)} onChange={(value) => set(tab, value)}>
          {deck.categories.map((c) => {
            const n = deck.counts.by_category[c.id] ?? { total: 0, owner_turn: 0 }
            return (
              <Tab key={c.id} value={c.id} label={n.owner_turn > 0 ? `${c.label} ${n.total}・番${n.owner_turn}` : `${c.label} ${n.total}`}>
                <Page keys={deck.keys.filter((k) => k.category === c.id)} />
              </Tab>
            )
          })}
        </Tabs>
      ) : !v ? (
        <Text muted>読み込み中…</Text>
      ) : null}
    </Stack>
  )
}
