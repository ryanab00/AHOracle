<script setup>
import { onMounted, ref, watch } from 'vue'
import { money } from '~/utils/format'
import TsmCopy from '~/components/TsmCopy.vue'

const direction = ref('horde_to_ally')
const minListings = ref(3)
const data = ref({ items: [] })
const loading = ref(true)
const error = ref('')

async function load() {
  loading.value = true
  error.value = ''
  try {
    const res = await fetch(apiUrl('/arbitrage', { direction: direction.value, min_listings: minListings.value }))
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    data.value = await res.json()
  } catch (e) {
    error.value = `Couldn't load arbitrage (${e.message}).`
  } finally {
    loading.value = false
  }
}

onMounted(load)
watch([direction, minListings], load)
</script>

<template>
  <main class="mx-auto max-w-6xl px-4 py-5 space-y-3">
    <div class="flex flex-wrap items-end justify-between gap-3">
      <div>
        <h2 class="text-lg font-semibold">Cross-faction arbitrage</h2>
        <p class="max-w-2xl text-xs" style="color: var(--ink-2)">
          Buy every stack on the {{ data.from || '…' }} AH that's cheaper than what it would net on the {{ data.to || '…' }} AH
          (1c under their lowest listing, after the {{ Math.round((data.ah_cut || 0.05) * 100) }}% cut). Moving goods between
          factions needs a neutral AH or a cross-faction trade, so treat this as a map of price gaps.
        </p>
      </div>
      <div class="flex items-center gap-3 text-xs" style="color: var(--ink-2)">
        <TsmCopy :items="data.items.map((r) => r.item_id)" label="Copy buy list for TSM" />
        <div class="flex gap-1" role="group" aria-label="Direction">
          <button v-for="d in [['horde_to_ally', 'Horde → Alliance'], ['ally_to_horde', 'Alliance → Horde']]" :key="d[0]"
                  class="rounded px-2 py-1" :aria-pressed="direction === d[0]"
                  :style="{ background: direction === d[0] ? 'var(--panel-2)' : 'transparent', border: '1px solid var(--hairline)', color: direction === d[0] ? 'var(--ink)' : 'var(--ink-2)' }"
                  @click="direction = d[0]">{{ d[1] }}</button>
        </div>
        <label class="flex items-center gap-1">Min listings on destination
          <input v-model.number="minListings" type="number" min="1" max="50" class="num w-14 rounded px-2 py-1"
                 style="background: #000; border: 1px solid var(--hairline); color: var(--ink)" />
        </label>
      </div>
    </div>

    <p v-if="error" style="color: var(--down)">{{ error }}</p>
    <div class="panel overflow-x-auto p-2" :style="{ opacity: loading ? 0.5 : 1 }">
      <table class="term-table">
        <thead><tr><th>Item</th><th class="r">Buy from</th><th class="r">Sell at</th><th class="r">Units</th>
          <th class="r">Cost</th><th class="r">Profit</th><th class="r">ROI</th><th class="r">Dest. listings</th><th>Risk</th></tr></thead>
        <tbody>
          <tr v-for="r in data.items" :key="r.item_id">
            <td><NuxtLink :to="`/item/${r.item_id}`" class="hover:underline">{{ r.item_name }}</NuxtLink></td>
            <td class="r num">{{ money(r.buy_price) }}</td>
            <td class="r num">{{ money(r.sell_price) }}</td>
            <td class="r num">{{ r.qty_available }}</td>
            <td class="r num">{{ money(r.cost) }}</td>
            <td class="r num" style="color: var(--up)">+{{ money(r.total_profit) }}</td>
            <td class="r num">{{ r.roi }}%</td>
            <td class="r num">{{ r.dst_listings }}</td>
            <td class="text-xs" :title="r.risk.map((x) => x.text).join(' · ')"
                :style="{ color: r.risk.some((x) => x.code === 'control' || x.code === 'spike') ? 'var(--down)' : 'var(--ink-2)' }">
              {{ r.risk.length ? '⚠ ' + r.risk.map((x) => x.code === 'control' ? 'one seller' : x.code).join(', ') : '' }}
            </td>
          </tr>
          <tr v-if="!loading && !data.items.length"><td colspan="9" style="color: var(--ink-2)">No gaps above the AH cut right now.</td></tr>
        </tbody>
      </table>
    </div>
  </main>
</template>
