<script setup>
import { computed, ref } from 'vue'
import { money } from '~/utils/format'

// Rows from /consumables or /professions (ahoracle/crafting.py price_recipe).
const props = defineProps({
  rows: { type: Array, default: () => [] },
  showProfession: { type: Boolean, default: false },
  // Consumables: show required level (from scans, or "~" estimated) instead of recipe skill.
  showLevel: { type: Boolean, default: false },
})

const sortKey = ref('profit')
const sortDir = ref(-1)
const open = ref(new Set())

const COLUMNS = computed(() => [
  { key: 'output_name', label: 'Item' },
  props.showLevel ? { key: 'required_level', label: 'Lvl', num: true } : { key: 'skill', label: 'Skill', num: true },
  { key: 'unit_cost', label: 'Craft / unit', num: true },
  { key: 'sell_price', label: 'Sells for', num: true },
  { key: 'profit', label: 'Profit', num: true },
  { key: 'roi', label: 'ROI', num: true },
  { key: 'max_crafts', label: 'Max crafts', num: true },
])

const sorted = computed(() => {
  const k = sortKey.value, d = sortDir.value
  return [...props.rows].sort((a, b) => {
    const x = a[k], y = b[k]
    if (x == null && y == null) return 0
    if (x == null) return 1            // unknowns always last
    if (y == null) return -1
    return (typeof x === 'string' ? x.localeCompare(y) : x - y) * d
  })
})

function sortBy(k) {
  if (sortKey.value === k) sortDir.value *= -1
  else { sortKey.value = k; sortDir.value = k === 'output_name' ? 1 : -1 }
}

function toggle(id) {
  const s = new Set(open.value)
  s.has(id) ? s.delete(id) : s.add(id)
  open.value = s
}

const SOURCE_STYLE = {
  AH: 'var(--series-1)', Vendor: 'var(--ink-2)', Craft: 'var(--up)', Estimate: 'var(--accent)',
}
</script>

<template>
  <div class="overflow-x-auto">
    <table class="term-table">
      <thead>
        <tr>
          <th v-for="c in COLUMNS" :key="c.key" :class="c.num ? 'r' : ''" scope="col">
            <button class="uppercase hover:underline" :aria-sort="sortKey === c.key ? (sortDir > 0 ? 'ascending' : 'descending') : 'none'"
                    @click="sortBy(c.key)">
              {{ c.label }}{{ sortKey === c.key ? (sortDir > 0 ? ' ▲' : ' ▼') : '' }}
            </button>
          </th>
        </tr>
      </thead>
      <tbody>
        <template v-for="r in sorted" :key="r.spell_id">
          <tr class="cursor-pointer" :aria-expanded="open.has(r.spell_id)" @click="toggle(r.spell_id)">
            <td>
              <span class="mr-1 text-xs" style="color: var(--ink-2)">{{ open.has(r.spell_id) ? '▾' : '▸' }}</span>
              <NuxtLink :to="`/item/${r.output_item_id}`" class="hover:underline" @click.stop>{{ r.output_name }}</NuxtLink>
              <span v-if="r.units > 1" class="num ml-1 text-xs" style="color: var(--ink-2)">×{{ r.units }}</span>
              <span v-if="showProfession" class="ml-2 text-xs" style="color: var(--ink-2)">{{ r.profession }}</span>
              <span v-if="r.recorded" class="ml-2 rounded px-1 text-[10px]" style="border: 1px solid var(--hairline); color: var(--accent)" title="Recipe recorded in game by AHOracle players">recorded</span>
              <span v-if="r.missing.length" class="ml-2 text-xs" style="color: var(--down)" :title="`No price for: ${r.missing.join(', ')}`">⚠ unpriced reagent</span>
              <span v-else-if="r.estimated.length" class="ml-2 text-xs" style="color: var(--accent)" :title="`Short supply, estimated: ${r.estimated.join(', ')}`">≈ estimate</span>
            </td>
            <td v-if="showLevel" class="r num" :title="r.level_estimated ? 'Estimated from the recipe's skill; scans with addon 1.7+ record the real level' : ''">
              {{ r.level_estimated ? '~' : '' }}{{ r.required_level }}
            </td>
            <td v-else class="r num">{{ r.skill || '—' }}</td>
            <td class="r num">{{ r.unit_cost != null ? money(r.unit_cost) : (r.partial_cost ? `≥ ${money(r.partial_cost / r.units)}` : '—') }}</td>
            <td class="r num" :title="r.sell_listed ? 'Lowest current listing' : 'Recent price (not listed now)'">
              {{ money(r.sell_price) }}<span v-if="r.sell_price && !r.sell_listed" style="color: var(--ink-2)">*</span>
            </td>
            <td class="r num" :style="{ color: r.profit == null ? 'var(--ink-2)' : r.profit >= 0 ? 'var(--up)' : 'var(--down)' }">
              {{ r.profit == null ? '—' : (r.profit >= 0 ? '+' : '−') + money(Math.abs(r.profit)) }}
            </td>
            <td class="r num">{{ r.roi == null ? '—' : `${r.roi}%` }}</td>
            <td class="r num">{{ r.max_crafts ?? '∞' }}</td>
          </tr>
          <tr v-if="open.has(r.spell_id)">
            <td colspan="7" style="background: #141414">
              <table class="w-full text-xs">
                <thead><tr style="color: var(--ink-2)"><th class="text-left font-normal">Reagent</th><th class="text-right font-normal">Qty</th>
                  <th class="text-left font-normal pl-4">Source</th><th class="text-right font-normal">Unit</th><th class="text-right font-normal">Total</th>
                  <th class="text-right font-normal">On AH</th></tr></thead>
                <tbody>
                  <tr v-for="x in r.reagents" :key="x.item_id">
                    <td><NuxtLink :to="`/item/${x.item_id}`" class="hover:underline">{{ x.name }}</NuxtLink></td>
                    <td class="text-right num">{{ x.qty }}</td>
                    <td class="pl-4" :style="{ color: SOURCE_STYLE[x.source] || 'var(--down)' }">
                      {{ x.source || 'No price' }}{{ x.source === 'Vendor' ? ' (approx.)' : '' }}
                    </td>
                    <td class="text-right num">{{ money(x.unit) }}</td>
                    <td class="text-right num">{{ money(x.cost) }}</td>
                    <td class="text-right num">{{ x.ah_supply }}</td>
                  </tr>
                </tbody>
              </table>
              <p class="mt-1 text-[11px]" style="color: var(--ink-2)">
                Profit = sale price × {{ r.units }} after the AH cut − craft cost. Source: cheapest of AH, vendor, or crafting the reagent.
              </p>
            </td>
          </tr>
        </template>
        <tr v-if="!rows.length"><td colspan="7" style="color: var(--ink-2)">No recipes.</td></tr>
      </tbody>
    </table>
  </div>
</template>
