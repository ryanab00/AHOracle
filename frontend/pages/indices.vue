<script setup>
import { nextTick, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { useFactionStore } from '~/stores/faction'
import { basketParam, useCustomIndicesStore } from '~/stores/customIndices'
import { money } from '~/utils/format'
import Change from '~/components/Change.vue'
import IndexEditor from '~/components/IndexEditor.vue'
import LineChart from '~/components/LineChart.vue'

const faction = useFactionStore()
const custom = useCustomIndicesStore()
const route = useRoute()
const builtIn = ref([])
const mine = ref([])          // computed custom indices, same shape as built-in
const days = ref(90)
const loading = ref(true)
const editing = ref(null)     // basket being edited, or null

async function loadMine() {
  mine.value = await Promise.all(custom.list.map(async (c) => {
    const res = await fetch(apiUrl('/v1/market/index', { items: basketParam(c), faction: faction.current, days: days.value, label: c.name }))
    const data = res.ok ? await res.json() : { points: [], items: [], label: c.name }
    return { ...data, key: c.id, customId: c.id }
  }))
}

async function load() {
  loading.value = true
  try {
    const res = await fetch(apiUrl('/v1/market/indices', { faction: faction.current, days: days.value }))
    builtIn.value = res.ok ? await res.json() : []
    await loadMine()
  } finally {
    loading.value = false
  }
  await nextTick()
  if (route.hash) document.querySelector(route.hash)?.scrollIntoView({ block: 'start' })
}

function newIndex() {
  editing.value = { name: 'My index', items: [] }
}

function customize(idx) {
  editing.value = {
    id: idx.customId,
    name: idx.customId ? idx.label : `My ${idx.label}`,
    items: idx.items.map((i) => ({ item_id: i.item_id, name: i.item_name, qty: i.qty })),
  }
  window.scrollTo({ top: 0, behavior: 'smooth' })
}

async function onSave(basket) {
  custom.upsert(basket)
  editing.value = null
  await loadMine()
}

async function onDelete(id) {
  custom.remove(id)
  editing.value = null
  await loadMine()
}

onMounted(() => { custom.load(); load() })
watch([() => faction.current, days], load)
</script>

<template>
  <main class="mx-auto max-w-6xl px-4 py-5 space-y-4">
    <div class="flex flex-wrap items-center justify-between gap-3">
      <div>
        <h2 class="text-lg font-semibold">Economy indices · {{ faction.current }}</h2>
        <p class="text-xs max-w-2xl" style="color: var(--ink-2)">
          Each index prices a basket at the day's lowest buyouts and is chain-linked from 100: a day's change only
          compares items priced on both days, so items going in and out of stock don't move it. Thin markets make these
          volatile. Customize any basket, or build your own.
        </p>
      </div>
      <div class="flex items-center gap-2">
        <div class="flex gap-1" role="group" aria-label="Time range">
          <button v-for="d in [30, 90, 180]" :key="d" class="num rounded px-2 py-1 text-xs"
                  :style="{ background: days === d ? 'var(--panel-2)' : 'transparent', border: '1px solid var(--hairline)', color: days === d ? 'var(--ink)' : 'var(--ink-2)' }"
                  :aria-pressed="days === d" @click="days = d">{{ d }}D</button>
        </div>
        <button class="rounded px-3 py-1 text-xs font-bold" style="background: var(--accent); color: #0b0b0b" @click="newIndex">+ New index</button>
      </div>
    </div>

    <IndexEditor v-if="editing" :key="editing.id || 'new'" :initial="editing"
                 @save="onSave" @cancel="editing = null" @delete="onDelete" />

    <p v-if="loading && !builtIn.length" style="color: var(--ink-2)">Loading…</p>

    <template v-for="(group, gi) in [{ title: 'Your indices', list: mine }, { title: 'Built-in', list: builtIn }]" :key="gi">
      <h3 v-if="group.list.length" class="panel-title pt-2">{{ group.title }}</h3>
      <section v-for="i in group.list" :id="i.key" :key="i.key" class="panel scroll-mt-24 p-4">
        <div class="flex flex-wrap items-baseline justify-between gap-2">
          <div>
            <h3 class="font-semibold">{{ i.label }}</h3>
            <p class="text-xs" style="color: var(--ink-2)">{{ i.description || `${i.items.length} items` }}</p>
          </div>
          <div class="num flex flex-wrap items-baseline gap-4 text-sm">
            <span class="text-2xl">{{ i.latest ?? '—' }}</span>
            <span>7d <Change :value="i.change_7d" /></span>
            <span>30d <Change :value="i.change_30d" /></span>
            <span style="color: var(--ink-2)">basket {{ money(i.cost) }}</span>
            <button class="rounded px-2 py-0.5 text-xs" style="border: 1px solid var(--hairline); color: var(--ink-2)" @click="customize(i)">
              {{ i.customId ? 'Edit' : 'Customize' }}
            </button>
          </div>
        </div>

        <LineChart class="mt-3" :points="i.points.map(p => [p.day, p.level])" :label="i.label" :format="v => v.toFixed(1)" :height="200" />

        <details class="mt-3">
          <summary class="cursor-pointer text-xs" style="color: var(--ink-2)">Basket ({{ i.items.length }} items)</summary>
          <div class="overflow-x-auto">
            <table class="term-table mt-2">
              <thead><tr><th>Item</th><th class="r">Qty</th><th class="r">Ask</th><th class="r">Cost</th><th class="r">Share</th></tr></thead>
              <tbody>
                <tr v-for="it in i.items" :key="it.item_id">
                  <td><NuxtLink :to="`/item/${it.item_id}`" class="hover:underline">{{ it.item_name }}</NuxtLink></td>
                  <td class="r num">{{ it.qty }}</td>
                  <td class="r num">{{ money(it.ask) }}</td>
                  <td class="r num">{{ money(it.cost) }}</td>
                  <td class="r num">{{ it.share != null ? `${it.share}%` : '—' }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </details>
      </section>
    </template>
  </main>
</template>
