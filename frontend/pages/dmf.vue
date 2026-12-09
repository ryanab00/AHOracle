<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useFactionStore } from '~/stores/faction'
import { dayLabel, money } from '~/utils/format'
import TsmCopy from '~/components/TsmCopy.vue'

const faction = useFactionStore()
const days = ref(180)
const data = ref(null)
const loading = ref(true)
const error = ref('')

async function load() {
  loading.value = true
  error.value = ''
  try {
    const res = await fetch(apiUrl('/v1/market/dmf', { faction: faction.current, days: days.value, limit: 25 }))
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    data.value = await res.json()
  } catch (e) {
    error.value = `Couldn't load Darkmoon Faire data (${e.message}).`
  } finally {
    loading.value = false
  }
}

onMounted(load)
watch([() => faction.current, days], load)

const status = computed(() => data.value?.status)
const headline = computed(() => {
  const s = status.value
  if (!s) return ''
  if (s.phase === 'faire') return `The Faire is open in ${s.current.location} until ${dayLabel(s.current.closes - 86400)}`
  if (s.phase === 'setup') return `The Faire is setting up in ${s.current.location}; it opens ${dayLabel(s.current.opens)}`
  return `Next Faire: ${s.next.location}, ${dayLabel(s.next.opens)}–${dayLabel(s.next.closes - 86400)} (in ${Math.ceil(s.days_until_next)} days)`
})
const cycles = computed(() => data.value?.faires?.length || 0)
const tables = computed(() => [
  { key: 'turn_ins', title: 'Ticket turn-ins', rows: data.value?.turn_ins || [],
    empty: 'No turn-in item has been scanned both in a Faire week and the weeks around it yet.' },
  { key: 'items', title: 'Biggest Faire premium', rows: data.value?.items || [],
    empty: 'Not enough history around past Faires yet.' },
  { key: 'laggards', title: 'Cheapest during the Faire', rows: data.value?.laggards || [],
    empty: 'Not enough history around past Faires yet.' },
])
function sign(n) { return n === null || n === undefined ? '—' : `${n > 0 ? '+' : ''}${n}%` }
function tone(n) { return n > 2 ? 'var(--up)' : n < -2 ? 'var(--down)' : 'var(--ink-2)' }
</script>

<template>
  <main class="mx-auto max-w-6xl px-4 py-5 space-y-4">
    <div class="flex flex-wrap items-end justify-between gap-3">
      <div>
        <h2 class="text-lg font-semibold">Darkmoon Faire · {{ faction.current }}</h2>
        <p class="max-w-2xl text-xs" style="color: var(--ink-2)">
          How prices move in Faire weeks. For each past Faire, an item's average ask during the open week is compared
          with the two weeks before setup and the two weeks after it closes; the figure shown is the median across
          Faires, so one odd week can't dominate. Units gone/day compares how fast stock leaves the AH; one scan a
          day is enough for both. Fewer Faires means weaker evidence.
        </p>
      </div>
      <label class="flex items-center gap-2 text-xs" style="color: var(--ink-2)">History
        <select v-model.number="days" class="rounded px-2 py-1"
                style="background: #000; border: 1px solid var(--hairline); color: var(--ink)">
          <option :value="90">3 months</option><option :value="180">6 months</option><option :value="365">1 year</option>
        </select>
      </label>
    </div>

    <p v-if="error" style="color: var(--down)">{{ error }}</p>

    <div v-if="status" class="panel flex flex-wrap items-center justify-between gap-3 p-3">
      <div>
        <span class="num rounded px-2 py-0.5 text-xs font-bold"
              :style="{ background: status.phase === 'off' ? 'var(--panel-2)' : 'var(--accent)', color: status.phase === 'off' ? 'var(--ink-2)' : '#000' }">
          {{ status.phase === 'faire' ? 'OPEN' : status.phase === 'setup' ? 'SETUP' : 'OFF WEEK' }}
        </span>
        <span class="ml-2">{{ headline }}</span>
      </div>
      <span class="text-xs" style="color: var(--ink-2)">
        {{ cycles }} Faire{{ cycles === 1 ? '' : 's' }} in this window · sets up the first Friday, open the following Mon–Sun
      </span>
    </div>

    <div v-for="t in tables" :key="t.key" class="panel overflow-x-auto p-2" :style="{ opacity: loading ? 0.5 : 1 }">
      <div class="flex items-center justify-between px-1 pb-1">
        <h3 class="text-sm font-semibold">{{ t.title }}</h3>
        <TsmCopy :items="t.rows.map((r) => r.item_id)" />
      </div>
      <table class="term-table">
        <thead><tr><th>Item</th><th class="r">Normal weeks</th><th class="r">Faire week</th><th class="r">Premium</th>
          <th class="r" title="Units leaving the AH per day (sold or expired), Faire week vs. normal weeks">Units gone/day</th><th class="r">Faires</th></tr></thead>
        <tbody>
          <tr v-for="r in t.rows" :key="r.item_id">
            <td><NuxtLink :to="`/item/${r.item_id}`" class="hover:underline">{{ r.item_name }}</NuxtLink></td>
            <td class="r num">{{ money(r.base_ask) }}</td>
            <td class="r num">{{ money(r.faire_ask) }}</td>
            <td class="r num" :style="{ color: tone(r.premium_pct) }">{{ sign(r.premium_pct) }}</td>
            <td class="r num" :style="{ color: tone(r.sales_change_pct) }">{{ sign(r.sales_change_pct) }}</td>
            <td class="r num">{{ r.cycles }}</td>
          </tr>
          <tr v-if="!loading && !t.rows.length"><td colspan="6" style="color: var(--ink-2)">{{ t.empty }}</td></tr>
        </tbody>
      </table>
    </div>
  </main>
</template>
