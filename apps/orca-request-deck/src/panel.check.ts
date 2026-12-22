// `orca plugin check` renders the panel once per scenario, each with the worker on a fresh host.
// sample（朝）・sampleDesk（机）・sampleNight（夜）はダミーの deck（src/sample.ts）を storage に置き、実の deck.json を読まずに描く。
// `orca plugin shot . --scenario sample` もこれを使う。
import { defineCheck } from 'orca/testing'
import { sampleDeck } from './sample'

export default defineCheck({
  sample: { storage: { sampleDeck }, persisted: { plugin: { scene: 'morning' } } },
  sampleDesk: { storage: { sampleDeck }, persisted: { plugin: { scene: 'desk' } } },
  sampleNight: { storage: { sampleDeck }, persisted: { plugin: { scene: 'night' } } }
})
