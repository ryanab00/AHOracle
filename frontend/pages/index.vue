<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useFactionStore } from '~/stores/faction'
import { useWatchlistStore } from '~/stores/watchlist'
import { basketParam, useCustomIndicesStore } from '~/stores/customIndices'
import { ago, compact, money } from '~/utils/format'
import Change from '~/components/Change.vue'
import Sparkline from '~/components/Sparkline.vue'

const faction = useFactionStore()
const watchlist = useWatchlistStore()
const custom = useCustomIndicesStore()

const overview = ref(null)
const indices = ref([])
const movers = ref({ gainers: [], losers: [] })
const quotes = ref([])
const loading = ref(true)
const nextScan = ref(null)   // the most urgent scan suggestion, if any

async function get(path, params) {
  const res = await fetch(apiUrl(path, params))
  if (!res.ok) throw new Error(`${path}: ${res.status}`)
  return res.json()
}

async function load() {
  loading.value = true
  const f = faction.current
  try {
    const [o, idx, mv] = await Promise.all([
      get('/v1/market/overview'),
      get('/v1/market/indices', { faction: f, days: 60 }),
      get('/v1/market/movers', { faction: f, limit: 8 }),
    ])
    overview.value = o
    // Your own indices first, then the built-in ones.
    const mine = await Promise.all(custom.list.map(async (c) => {
      const d = await get('/v1/market/index', { items: basketParam(c), faction: f, days: 60, label: c.name })
      return { ...d, key: c.id }
    }).map((p) => p.catch(() => null)))
    indices.value = [...mine.filter(Boolean), ...idx]
    movers.value = mv
  } catch (e) {
    console.error(e)
  } finally {
    loading.value = false
  }
  loadQuotes()
  get('/v1/market/health').then((h) => { nextScan.value = h.suggestions.find((s) => s.priority < 3) || null })
    .catch(() => { nextScan.value = null })
}

async function loadQuotes() {
  if (!watchlist.items.length) { quotes.value = []; return }
  try {
    quotes.value = await get('/v1/market/quotes', { faction: faction.current, items: watchlist.items.join(',') })
  } catch (e) { console.error(e) }
}

const book = computed(() => overview.value?.factions?.[faction.current] || null)
const otherFaction = computed(() => (faction.current === 'Horde' ? 'Alliance' : 'Horde'))
const otherBook = computed(() => overview.value?.factions?.[otherFaction.value] || null)

onMounted(() => { watchlist.load(); custom.load(); load() })
watch(() => faction.current, load)
watch(() => watchlist.items.join(','), loadQuotes)
</script>

<template>
  <main class="mx-auto max-w-7xl px-4 py-5 space-y-4">
    <NuxtLink v-if="nextScan" to="/health" class="panel block px-3 py-2 text-sm hover:brightness-125"
              :style="{ borderColor: nextScan.priority === 1 ? 'var(--down)' : 'var(--accent)' }">
      <span :style="{ color: nextScan.priority === 1 ? 'var(--down)' : 'var(--accent)' }">●</span>
      {{ nextScan.text }} <span class="text-xs" style="color: var(--ink-2)">Data health →</span>
    </NuxtLink>
    <div class="flex flex-wrap items-baseline justify-between gap-2">
      <h2 class="text-lg font-semibold">
        {{ overview?.realm?.name || '…' }} · {{ faction.current }} market
      </h2>
      <p class="text-xs" style="color: var(--ink-2)">
        Prices are the day's lowest unit buyout. Last full scan {{ ago(book?.last_scan) }}.
      </p>
    </div>

    <!-- Market size -->
    <section class="grid grid-cols-2 gap-3 md:grid-cols-5" aria-label="Market size">
      <div class="panel p-3">
        <p class="panel-title">AH market cap</p>
        <p class="num mt-1 text-2xl">{{ book ? compact(Math.round(book.market_cap / 10000)) + 'g' : '—' }}</p>
        <p class="text-xs mt-1" style="color: var(--ink-2)">{{ otherFaction }}: {{ otherBook ? compact(Math.round(otherBook.market_cap / 10000)) + 'g' : '—' }}</p>
      </div>
      <div class="panel p-3">
        <p class="panel-title">Listings</p>
        <p class="num mt-1 text-2xl">{{ book ? book.listings.toLocaleString() : '—' }}</p>
        <p class="text-xs mt-1" style="color: var(--ink-2)">{{ otherFaction }}: {{ otherBook ? otherBook.listings.toLocaleString() : '—' }}</p>
      </div>
      <div class="panel p-3">
        <p class="panel-title">Units listed</p>
        <p class="num mt-1 text-2xl">{{ book ? compact(book.units) : '—' }}</p>
        <p class="text-xs mt-1" style="color: var(--ink-2)">{{ otherFaction }}: {{ otherBook ? compact(otherBook.units) : '—' }}</p>
      </div>
      <div class="panel p-3">
        <p class="panel-title">Distinct items</p>
        <p class="num mt-1 text-2xl">{{ book ? book.items.toLocaleString() : '—' }}</p>
        <p class="text-xs mt-1" style="color: var(--ink-2)">{{ otherFaction }}: {{ otherBook ? otherBook.items.toLocaleString() : '—' }}</p>
      </div>
      <div class="panel p-3">
        <p class="panel-title">Sellers</p>
        <p class="num mt-1 text-2xl">{{ book?.sellers ? book.sellers.toLocaleString() : '—' }}</p>
        <p class="text-xs mt-1" style="color: var(--ink-2)">{{ book && !book.sellers ? 'Scan source records no sellers' : `${otherFaction}: ${otherBook?.sellers || '—'}` }}</p>
      </div>
    </section>

    <!-- Indices -->
    <section aria-labelledby="idx-title">
      <div class="mb-2 flex items-baseline justify-between">
        <h3 id="idx-title" class="panel-title">Economy indices · base 100</h3>
        <NuxtLink to="/indices" class="text-xs hover:underline" style="color: var(--series-1)">All indices →</NuxtLink>
      </div>
      <div class="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
        <NuxtLink v-for="i in indices" :key="i.key" :to="`/indices#${i.key}`" class="panel block p-3 hover:brightness-125">
          <p class="text-sm font-medium">{{ i.label }}</p>
          <div class="mt-1 flex items-baseline justify-between">
            <span class="num text-xl">{{ i.latest ?? '—' }}</span>
            <Change :value="i.change_7d" />
          </div>
          <p class="num text-xs" style="color: var(--ink-2)">Basket {{ money(i.cost) }} · 30d <Change :value="i.change_30d" /></p>
          <Sparkline class="mt-2" :points="i.points.map(p => [p.day, p.level])" :width="200" :height="34" :format="v => v.toFixed(1)" />
        </NuxtLink>
        <p v-if="!loading && !indices.length" class="text-sm" style="color: var(--ink-2)">No index data for this faction yet.</p>
      </div>
    </section>

    <div class="grid grid-cols-1 gap-4 lg:grid-cols-3">
      <!-- Movers -->
      <section id="movers" class="panel p-3 lg:col-span-2" aria-labelledby="mov-title">
        <div class="flex flex-wrap items-baseline justify-between gap-x-3">
          <h3 id="mov-title" class="panel-title">Movers vs. 30-day median</h3>
          <span class="text-xs" style="color: var(--ink-2)">Items with 3+ listings that moved more than 1 robust σ</span>
        </div>
        <div class="mt-2 grid grid-cols-1 gap-4 md:grid-cols-2">
          <div v-for="side in ['gainers', 'losers']" :key="side" class="overflow-x-auto">
            <p class="text-xs mb-1 font-medium" :style="{ color: side === 'gainers' ? 'var(--up)' : 'var(--down)' }">
              {{ side === 'gainers' ? '▲ Gainers' : '▼ Losers' }}
            </p>
            <table class="term-table">
              <thead><tr><th>Item</th><th class="r">Ask</th><th class="r">Change</th></tr></thead>
              <tbody>
                <tr v-for="m in movers[side]" :key="m.item_id">
                  <td class="max-w-[12rem] truncate"><NuxtLink :to="`/item/${m.item_id}`" class="hover:underline">{{ m.item_name }}</NuxtLink></td>
                  <td class="r num" :title="`30-day median ${money(m.baseline)}, ${m.listings} listings`">{{ money(m.ask) }}</td>
                  <td class="r"><Change :value="m.change_pct" :digits="0" /></td>
                </tr>
                <tr v-if="!movers[side].length"><td colspan="3" style="color: var(--ink-2)">None right now.</td></tr>
              </tbody>
            </table>
          </div>
        </div>
      </section>

      <!-- Watchlist -->
      <section class="panel p-3" aria-labelledby="wl-title">
        <div class="flex items-baseline justify-between">
          <h3 id="wl-title" class="panel-title">Watchlist · {{ watchlist.active }}</h3>
          <NuxtLink to="/watchlist" class="text-xs hover:underline" style="color: var(--series-1)">Manage →</NuxtLink>
        </div>
        <table class="term-table mt-2">
          <thead><tr><th>Item</th><th class="r">Ask</th><th class="r">7d</th></tr></thead>
          <tbody>
            <tr v-for="q in quotes" :key="q.item_id">
              <td class="max-w-[10rem] truncate"><NuxtLink :to="`/item/${q.item_id}`" class="hover:underline">{{ q.item_name }}</NuxtLink></td>
              <td class="r num">{{ money(q.ask) }}</td>
              <td class="r"><Change :value="q.change_7d" :digits="0" /></td>
            </tr>
            <tr v-if="!quotes.length"><td colspan="3" style="color: var(--ink-2)">Empty. Try <span class="num" style="color: var(--accent)">WL ADD black lotus</span>.</td></tr>
          </tbody>
        </table>
      </section>
    </div>
  </main>
</template>
