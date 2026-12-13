// `orca plugin check` renders the panel once per scenario, each with the worker on a fresh host.
// sample はダミーの deck（src/sample.ts）を storage に置き、実の deck.json を読まずに描く。
// `orca plugin shot . --scenario sample` もこれを使う。
import { defineCheck } from 'orca/testing'
import { sampleDeck } from './sample'

export default defineCheck({
  sample: { storage: { sampleDeck } },
  sampleMoney: { storage: { sampleDeck }, persisted: { plugin: { tab: 'money' } } }
})
