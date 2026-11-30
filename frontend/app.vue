<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useFactionStore } from '~/stores/faction'
import { useRealmStore } from '~/stores/realm'
import { useToolStore } from '~/stores/tool'

const factionStore = useFactionStore()
const realmStore = useRealmStore()
const toolStore = useToolStore()

const realmValue = computed({
  get: () => realmStore.key,
  set: (v) => {
    const r = realmStore.realms.find((x) => `${x.region}-${x.slug}` === v)
    if (r) realmStore.select(r.region, r.slug)
  },
})

const links = [
  { to: '/', code: 'OV', label: 'Overview' },
  { to: '/indices', code: 'IDX', label: 'Indices' },
  { to: '/watchlist', code: 'WL', label: 'Watchlist' },
  { to: '/analyst', code: 'ASK', label: 'Analyst' },
  { to: '/auctions', code: 'AH', label: 'Auction House' },
  { to: '/consumables', code: 'CON', label: 'Consumables' },
  { to: '/professions', code: 'PROF', label: 'Professions' },
  { to: '/arbitrage', code: 'ARB', label: 'Arbitrage' },
  { to: '/upload', code: 'UP', label: 'Upload' },
]

const flavorLabel = { forever: 'Forever', era: 'Era', hardcore: 'Hardcore', sod: 'SoD', anniversary: 'Anniversary', tbc: 'TBC', unknown: 'Other' }
// Realms grouped by game type for the realm picker; connected realms appear as one entry.
const realmGroups = computed(() => {
  const groups = {}
  for (const r of realmStore.realms) (groups[r.flavor] ||= []).push(r)
  return Object.keys(flavorLabel).filter((f) => groups[f]).map((f) => ({ label: flavorLabel[f], realms: groups[f] }))
})

// Now holds an object like { Horde: 16999999, Alliance: 16999998 }
const scanTimes = ref({ Horde: 0, Alliance: 0, Neutral: 0 })

// Neutral (Forever's Blackwater AH, or Classic's goblin AH) joins the cycle
// only on realms that have data for it.
const factionCycle = computed(() => (scanTimes.value.Neutral ? ['Horde', 'Alliance', 'Neutral'] : ['Horde', 'Alliance']))
const toggleFaction = () => {
  const order = factionCycle.value
  factionStore.setFaction(order[(order.indexOf(factionStore.current) + 1) % order.length])
}
const isForever = computed(() => realmStore.realms.find((r) => `${r.region}-${r.slug}` === realmStore.key)?.flavor === 'forever')
const factionLabel = computed(() => (factionStore.current === 'Neutral' ? (isForever.value ? 'Blackwater' : 'Neutral') : factionStore.current))

const factionClass = computed(() =>
  ({ Horde: 'faction-horde', Alliance: 'faction-alliance' })[factionStore.current] || 'faction-neutral'
)

async function loadScanTimes() {
  try {
    const res = await fetch(apiUrl('/last_scan'))
    if (res.ok) scanTimes.value = await res.json()
  } catch (e) {
    console.error("Failed to fetch last scan time")
  }
}

onMounted(async () => {
  factionStore.load()       // before pages render, so they fetch the remembered faction
  await realmStore.load()
  loadScanTimes()
})

watch(() => realmStore.key, loadScanTimes)
// Leaving a realm with a neutral AH for one without: fall back to Horde.
watch(scanTimes, (t) => { if (factionStore.current === 'Neutral' && !t.Neutral) factionStore.setFaction('Horde') })
</script>

<template>
  <div class="min-h-screen">
    <header class="sticky top-0 z-40 border-b" style="background: #000; border-color: var(--grid)">
      <div class="mx-auto flex max-w-7xl flex-wrap items-center gap-x-4 gap-y-2 px-4 py-2">
        <NuxtLink to="/" class="num text-lg font-bold tracking-widest" style="color: var(--accent)">AHORACLE</NuxtLink>
        <CommandBar class="order-last md:order-none" />

        <div class="ml-auto flex items-center gap-3">
          <select
            v-if="realmStore.realms.length" v-model="realmValue" aria-label="Realm"
            class="num rounded px-2 py-1 text-xs" style="background: var(--panel); border: 1px solid var(--hairline); color: var(--ink)"
          >
            <optgroup v-for="g in realmGroups" :key="g.label" :label="g.label">
              <option v-for="r in g.realms" :key="`${r.region}-${r.slug}`" :value="`${r.region}-${r.slug}`">
                {{ r.region }} · {{ r.name }}{{ r.connected?.length ? ` +${r.connected.length} connected` : '' }}
              </option>
            </optgroup>
          </select>
          <span v-else-if="realmStore.loaded" class="text-xs" style="color: var(--ink-2)">No realms yet</span>

          <div class="num hidden text-right text-[11px] leading-tight sm:block" style="color: var(--ink-2)" title="Last full scan per faction">
            <div>H {{ toolStore.formatTimeAgo(scanTimes.Horde) }}</div>
            <div>A {{ toolStore.formatTimeAgo(scanTimes.Alliance) }}</div>
            <div v-if="scanTimes.Neutral">N {{ toolStore.formatTimeAgo(scanTimes.Neutral) }}</div>
          </div>

          <button @click="toggleFaction" class="rounded border px-3 py-1 text-xs font-bold" :class="factionClass"
                  :aria-label="`Faction: ${factionStore.current}. Click to switch.`">
            {{ factionLabel }}
          </button>
        </div>
      </div>

      <nav class="mx-auto flex max-w-7xl gap-1 overflow-x-auto px-4 pb-1.5 text-xs" aria-label="Main">
        <NuxtLink v-for="l in links" :key="l.to" :to="l.to"
                  class="whitespace-nowrap rounded px-2 py-1 hover:brightness-150"
                  :active-class="l.to === '/' ? '' : 'nav-active'" exact-active-class="nav-active"
                  style="color: var(--ink-2)">
          <span class="num mr-1" style="color: var(--accent)">{{ l.code }}</span>{{ l.label }}
        </NuxtLink>
      </nav>
    </header>

    <div v-if="isForever" class="mx-auto max-w-7xl px-4 pt-2 text-[11px]" style="color: var(--ink-2)">
      <span class="num" style="color: var(--accent)">LIVE</span>
      WoW Forever prices come straight from Blizzard's auction house API (refreshed about hourly) and
      aren't stored, so there's no long-term price history; no scanning or uploads needed.
    </div>

    <!-- Keyed on realm so every page reloads its data when the realm changes. -->
    <NuxtPage v-if="realmStore.loaded" :key="realmStore.key" />
  </div>
</template>

<style>
.nav-active { background: var(--panel-2); color: var(--ink) !important; }
</style>
