// 依頼デッキの欄。Stream Deck の見た目に寄せて、1キー＝1アイテムか1物件を格子に並べる。
// 色は「次の一手が誰か」: 橙＝松野さん・青＝AI・灰＝相手待ち／予定。押せばその画面を開く。
// deck.json を読むだけ（worker 経由）。書き込み・送信はしない。
// アイテム519（Stream Deck の作りから3つ）:
//   ①状態キー: 押す前に色と数で分かる（松野さんの番・止まった定時・続く赤。1以上は赤）
//   ②場面: 朝・机・夜で上に出す状態キー・まとめ押し・既定のタブを替える。どの場面も「松野さんの番」を先頭に
//   ③まとめ押し: 毎日同じ順に開く画面を1キーに（開くだけ。承認・送信・削除・お金は1押しにしない）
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
  Select,
  set,
  Stack,
  Tab,
  Tabs,
  Text,
  type DeckKey,
  type DeckMacro,
  type DeckNext,
  type DeckScene,
  type DeckStatus,
  type DeckView,
  type PanelContext,
  type Tone
} from 'orca'
import { pickScene, scenesOf } from './scene'

const view = atom<DeckView | null>(null)
const failure = atom<string | null>(null)
const tab = atom('tab', 'buy', { persist: 'plugin' })
/** 'auto'＝時刻で選ぶ。朝・机・夜の id で固定もできる。 */
const sceneChoice = atom('scene', 'auto', { persist: 'plugin' })
const notice = atom<string | null>(null)
/** 最後に既定のタブを当てた場面（場面が替わった時だけタブを替え、同じ場面の中の手の切り替えは残す）。 */
let appliedScene: string | null = null

function currentScene(v: DeckView | null): DeckScene {
  return pickScene(scenesOf(v?.deck ?? null), read(sceneChoice), new Date().getHours())
}

function applyScene(v: DeckView | null): void {
  const scene = currentScene(v)
  if (scene.id !== appliedScene) {
    appliedScene = scene.id
    set(tab, scene.tab)
  }
}

function setView(v: DeckView): void {
  set(view, v)
  applyScene(v)
}

const TONE: Record<DeckNext, Tone> = { owner: 'warning', ai: 'accent', other: 'neutral', later: 'neutral' }
const GROUPS: { next: DeckNext; label: string; open: boolean }[] = [
  { next: 'owner', label: '松野さんの番', open: false },
  { next: 'ai', label: 'AI が進めている', open: true },
  { next: 'other', label: '相手待ち', open: false },
  { next: 'later', label: '予定', open: false }
]

async function refresh(): Promise<void> {
  try {
    setView(await plugin.request('deck.get'))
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

async function runMacro(m: DeckMacro): Promise<void> {
  try {
    const r = await plugin.request('deck.macro', { id: m.id })
    if (r.tab) set(tab, r.tab)
    set(notice, `${m.label}: ${r.opened}画面を開きました`)
    set(failure, null)
  } catch (error) {
    set(failure, `まとめ押しできません: ${(error as Error).message}`)
  }
}

export function setup(ctx: PanelContext): void {
  appliedScene = null
  ctx.subscriptions.push(plugin.on('deck.changed', (payload) => setView(payload)))
  void refresh()
}

function StatusKey({ s }: { s: DeckStatus }) {
  const value = s.value === null ? '-' : `${s.value}${s.unit ?? ''}`
  const sub = s.value === null ? '読めず' : [s.detail, s.old ? '古い' : null].filter(Boolean).join(' · ')
  return (
    <Box border={s.tone} background={s.tone} radius="md" padding="xs" gap="xs">
      <Row justify="between" gap="xs">
        <Text size="xs" muted truncate>
          {s.label}
        </Text>
        {s.url ? <IconButton icon="open-external" label={`${s.label}を開く`} variant="ghost" size="sm" onPress={() => open(s.key)} /> : null}
      </Row>
      <Text size="md" weight="semibold" tone={s.tone}>
        {value}
      </Text>
      {sub ? (
        <Text size="xs" muted truncate>
          {sub}
        </Text>
      ) : null}
    </Box>
  )
}

function SceneTop({ v, scene }: { v: DeckView; scene: DeckScene }) {
  const deck = v.deck
  if (!deck) return null
  const statusById = new Map((deck.status ?? []).map((s) => [s.id, s]))
  const status = scene.status.flatMap((id) => {
    const s = statusById.get(id)
    return s ? [s] : []
  })
  const macros = [...(deck.macros ?? [])].sort(
    (a, b) => Number(!scene.macros.includes(a.id)) - Number(!scene.macros.includes(b.id))
  )
  const owner = deck.keys.filter((k) => k.next === 'owner')
  const usage = deck.usage
  return (
    <Stack gap="sm">
      {status.length > 0 ? (
        <Grid minItemWidth="xs" gap="xs">
          {status.map((s) => (
            <StatusKey key={s.key} s={s} />
          ))}
        </Grid>
      ) : null}
      {macros.length > 0 ? (
        <Stack gap="xs">
          <Row gap="xs" wrap>
            {macros.map((m) => (
              <Button
                key={m.key}
                size="sm"
                variant={scene.macros.includes(m.id) ? 'solid' : 'outline'}
                icon="play"
                tooltip={m.note ?? m.label}
                onPress={() => runMacro(m)}
              >
                {m.label}
              </Button>
            ))}
          </Row>
          <Text size="xs" muted>
            {usage && usage.candidates.length > 0
              ? `記録からの候補: ${usage.candidates.map((c) => `${c.labels.join('→')}（${c.days}日）`).join('・')}`
              : `まとめ押しは画面を開くだけ（承認・送信・削除・お金は1押しにしない）· 押した記録 ${usage?.presses ?? 0}回`}
          </Text>
        </Stack>
      ) : null}
      {owner.length > 0 ? (
        <Stack gap="xs">
          <Text size="sm" weight="semibold" tone="warning">
            {`松野さんの番 ${owner.length}（全区分）`}
          </Text>
          <Grid minItemWidth="sm" gap="xs">
            {owner.map((k) => (
              <DeckButton key={k.key} k={k} />
            ))}
          </Grid>
        </Stack>
      ) : null}
    </Stack>
  )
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
  const note = read(notice)
  const deck = v?.deck ?? null
  const ownerTurn = deck?.counts.owner_turn ?? 0
  const scenes = scenesOf(deck)
  const choice = read(sceneChoice)
  const scene = pickScene(scenes, choice, new Date().getHours())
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
      {deck ? (
        <Row gap="xs" align="center">
          <Text size="xs" muted>
            場面
          </Text>
          <Select
            label="場面"
            value={choice}
            options={[
              { value: 'auto', label: `自動（今は${pickScene(scenes, 'auto', new Date().getHours()).label}）` },
              ...scenes.map((s) => ({ value: s.id, label: s.label }))
            ]}
            onChange={(value) => {
              set(sceneChoice, value)
              appliedScene = null
              applyScene(v)
            }}
          />
        </Row>
      ) : null}
      {err ? <Callout tone="danger">{err}</Callout> : null}
      {note ? (
        <Text size="xs" muted>
          {note}
        </Text>
      ) : null}
      {v && deck ? <SceneTop v={v} scene={scene} /> : null}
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
