<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useFactionStore } from '~/stores/faction'
import { useItemStore } from '~/stores/item'
import { useWatchlistStore } from '~/stores/watchlist'
import { money } from '~/utils/format'
import BarChart from '~/components/BarChart.vue'
import Change from '~/components/Change.vue'
import LineChart from '~/components/LineChart.vue'
import OrderBook from '~/components/OrderBook.vue'

const route = useRoute()
const router = useRouter()
const factionStore = useFactionStore()
const itemStore = useItemStore()
const watchlist = useWatchlistStore()
const quote = ref(null)
const risk = ref([])
const RISK_COLOR = { control: 'var(--down)', spike: 'var(--accent)', dip: 'var(--up)', thin: 'var(--ink-2)' }

const itemId = computed(() => Number(route.params.id))

async function load() {
  itemStore.fetchItem(itemId.value)
  try {
    const res = await fetch(apiUrl('/v1/market/quotes', { faction: factionStore.current, items: itemId.value }))
    quote.value = res.ok ? (await res.json())[0] : null
  } catch { quote.value = null }
  try {
    const res = await fetch(apiUrl('/v1/market/risk', { faction: factionStore.current, items: itemId.value }))
    risk.value = res.ok ? ((await res.json())[itemId.value] || []) : []
  } catch { risk.value = [] }
}

const f = computed(() => factionStore.current)
// Chart range. Data is daily (one scan a day is enough), so the shortest range is a week.
const RANGES = [['7d', 7], ['1m', 30], ['3m', 91], ['1y', 365], ['All', null]]
const range = ref('3m')
const inRange = computed(() => {
  const days = Object.fromEntries(RANGES)[range.value]
  const hist = itemStore.history
  if (!days || !hist.length) return hist
  const newest = Math.max(...hist.map((h) => h.time))
  return hist.filter((h) => h.time > newest - days * 86400000)
})
const pricePoints = computed(() => inRange.value
  .filter((h) => h[`${f.value}Price`] != null)
  .map((h) => [h.time / 1000, h[`${f.value}Price`]]))
const volumePoints = computed(() => inRange.value
  .filter((h) => h[`${f.value}Price`] != null || h[`${f.value}Volume`])
  .map((h) => [h.time / 1000, h[`${f.value}Volume`] || 0]))
// Both charts share one time range so their days line up vertically.
const xRange = computed(() => {
  const days = [...pricePoints.value, ...volumePoints.value].map((p) => p[0])
  return days.length ? { min: Math.min(...days) - 43200, max: Math.max(...days) + 43200 } : { min: null, max: null }
})
const otherSources = computed(() => itemStore.history.some((h) => (h[`${f.value}Source`] || 'scan') !== 'scan'))

onMounted(() => { watchlist.load(); load() })
watch(() => factionStore.current, load)
</script>

<template>
  <main class="mx-auto max-w-6xl px-4 py-5 space-y-4">
    <div v-if="itemStore.loading && !itemStore.stats" style="color: var(--ink-2)">Loading…</div>

    <template v-else-if="itemStore.stats">
      <div class="flex flex-wrap items-start justify-between gap-3">
        <div>
          <button class="text-xs hover:underline" style="color: var(--ink-2)" @click="router.back()">← Back</button>
          <h2 class="text-2xl font-semibold">{{ itemStore.stats.item.item_name }}</h2>
          <p class="num text-xs" style="color: var(--ink-2)">#{{ itemStore.stats.item.item_id }} · {{ f }}</p>
        </div>
        <button class="rounded border px-3 py-1.5 text-sm" :aria-pressed="watchlist.has(itemId)"
                :style="{ borderColor: 'var(--accent)', color: watchlist.has(itemId) ? '#0b0b0b' : 'var(--accent)', background: watchlist.has(itemId) ? 'var(--accent)' : 'transparent' }"
                @click="watchlist.toggle(itemId)">
          {{ watchlist.has(itemId) ? '★ Watching' : '☆ Watch' }} <span class="text-xs opacity-70">({{ watchlist.active }})</span>
        </button>
      </div>

      <div v-if="risk.length" class="flex flex-wrap gap-2" aria-label="Risk flags">
        <span v-for="r in risk" :key="r.code" class="rounded px-2 py-0.5 text-xs"
              :style="{ border: `1px solid ${RISK_COLOR[r.code]}`, color: RISK_COLOR[r.code] }">⚠ {{ r.text }}</span>
      </div>

      <!-- Quote strip -->
      <section class="grid grid-cols-2 gap-3 sm:grid-cols-5" aria-label="Quote">
        <div class="panel p-3"><p class="panel-title">Ask</p><p class="num mt-1 text-xl">{{ money(quote?.ask) }}</p></div>
        <div class="panel p-3"><p class="panel-title">Market value</p><p class="num mt-1 text-xl">{{ money(quote?.market) }}</p></div>
        <div class="panel p-3"><p class="panel-title">1 day</p><p class="mt-1 text-xl"><Change :value="quote?.change_1d ?? null" /></p></div>
        <div class="panel p-3"><p class="panel-title">7 days</p><p class="mt-1 text-xl"><Change :value="quote?.change_7d ?? null" /></p></div>
        <div class="panel p-3"><p class="panel-title">Supply</p><p class="num mt-1 text-xl">{{ quote?.supply ?? '—' }}</p></div>
      </section>

      <!-- Price and volume: two aligned charts, one axis each -->
      <section class="panel p-4">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <h3 class="panel-title">Price · market value (or lowest buyout)</h3>
          <div class="flex items-center gap-3">
            <span v-if="otherSources" class="text-xs" style="color: var(--ink-2)">Some days come from aux / Auctionator data</span>
            <div class="flex gap-1" role="group" aria-label="Chart range">
              <button v-for="[key] in RANGES" :key="key" class="num rounded px-2 py-0.5 text-xs" :aria-pressed="range === key"
                      :style="{ background: range === key ? 'var(--panel-2)' : 'transparent', border: '1px solid var(--hairline)', color: range === key ? 'var(--ink)' : 'var(--ink-2)' }"
                      @click="range = key">{{ key }}</button>
            </div>
          </div>
        </div>
        <LineChart class="mt-2" :points="pricePoints" label="Price" :format="money" :height="230" :x-min="xRange.min" :x-max="xRange.max" />
        <h3 class="panel-title mt-4">Units gone · sold or expired</h3>
        <BarChart class="mt-1" :points="volumePoints" label="Units" :height="100" :x-min="xRange.min" :x-max="xRange.max" />
      </section>

      <div class="grid grid-cols-1 gap-4 md:grid-cols-3">
        <section class="panel p-4 md:col-span-2">
          <h3 class="panel-title">Order book · cumulative units by price</h3>
          <OrderBook v-if="itemStore.depth.length > 0" class="mt-2" :data="itemStore.depth" :faction="f" />
          <p v-else class="mt-2 text-sm" style="color: var(--ink-2)">No current listings.</p>
        </section>
        <section class="panel p-4">
          <h3 class="panel-title">Listings ({{ itemStore.listings.length }})</h3>
          <div class="mt-2 max-h-72 overflow-y-auto">
            <table class="term-table">
              <thead><tr><th class="r">Stack</th><th class="r">Unit buyout</th></tr></thead>
              <tbody>
                <tr v-for="(l, i) in itemStore.listings" :key="i">
                  <td class="r num">{{ l.stack_size }}</td>
                  <td class="r num">{{ money(l.unit_buyout_price) }}</td>
                </tr>
                <tr v-if="!itemStore.listings.length"><td colspan="2" style="color: var(--ink-2)">None.</td></tr>
              </tbody>
            </table>
          </div>
        </section>
      </div>
    </template>
    <p v-else style="color: var(--ink-2)">Item not found.</p>
  </main>
</template>
