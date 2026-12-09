<script setup>
import { onMounted, reactive, ref, watch } from 'vue'
import { useFactionStore } from '~/stores/faction'
import { money } from '~/utils/format'
import TsmCopy from '~/components/TsmCopy.vue'

const faction = useFactionStore()
const opts = reactive({ profession: 'Alchemy', start: 1, target: 300, resale: false, recipe_items: false })
const data = ref(null)
const loading = ref(true)
const error = ref('')

async function load() {
  loading.value = true
  error.value = ''
  try {
    const res = await fetch(apiUrl('/v1/crafting/leveling', { ...opts, faction: faction.current }))
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || `HTTP ${res.status}`)
    data.value = await res.json()
  } catch (e) {
    error.value = `Couldn't plan that (${e.message}).`
  } finally {
    loading.value = false
  }
}

let t = null
watch(opts, () => { clearTimeout(t); t = setTimeout(load, 300) })
watch(() => faction.current, load)
onMounted(load)

const inputStyle = 'background: #000; border: 1px solid var(--hairline); color: var(--ink)'
const pct = (s) => `${((s - opts.start) / Math.max(1, opts.target - opts.start)) * 100}%`
</script>

<template>
  <main class="mx-auto max-w-6xl px-4 py-5 space-y-4">
    <div class="flex flex-wrap items-end justify-between gap-3">
      <div>
        <h2 class="text-lg font-semibold">Profession leveling · {{ faction.current }}</h2>
        <p class="max-w-2xl text-xs" style="color: var(--ink-2)">
          The cheapest recipes to craft at each skill point, from current AH prices. A recipe is cheapest per point when
          its craft cost divided by its chance to skill up is lowest; green recipes cost more per point than they look.
        </p>
      </div>
      <div class="flex flex-wrap items-center gap-3 text-xs" style="color: var(--ink-2)">
        <select v-model="opts.profession" aria-label="Profession" class="rounded px-2 py-1" :style="inputStyle">
          <option v-for="p in data?.professions || [opts.profession]" :key="p" :value="p">{{ p }}</option>
        </select>
        <label class="flex items-center gap-1">Skill
          <input v-model.number="opts.start" type="number" min="1" max="299" class="num w-16 rounded px-1 py-1" :style="inputStyle" />→
          <input v-model.number="opts.target" type="number" min="2" max="300" class="num w-16 rounded px-1 py-1" :style="inputStyle" />
        </label>
        <label class="flex items-center gap-1" title="Subtract what the crafted items sell for on the AH (after the cut)">
          <input v-model="opts.resale" type="checkbox" /> Sell what I craft</label>
        <label class="flex items-center gap-1" title="Include recipes learned from vendor or drop recipe items">
          <input v-model="opts.recipe_items" type="checkbox" /> Use bought recipes</label>
      </div>
    </div>

    <p v-if="error" style="color: var(--down)">{{ error }}</p>

    <template v-if="data">
      <section class="grid grid-cols-2 gap-3 sm:grid-cols-4" :style="{ opacity: loading ? 0.5 : 1 }">
        <div class="panel p-3"><p class="panel-title">Total cost</p><p class="num mt-1 text-xl">{{ money(data.total_cost) }}</p></div>
        <div class="panel p-3"><p class="panel-title">Skill</p><p class="num mt-1 text-xl">{{ data.start }} → {{ data.target }}</p></div>
        <div class="panel p-3"><p class="panel-title">Recipes used</p><p class="num mt-1 text-xl">{{ data.steps.length }}</p></div>
        <div class="panel p-3"><p class="panel-title">Crafts</p><p class="num mt-1 text-xl">{{ data.steps.reduce((n, s) => n + s.crafts, 0) }}</p></div>
      </section>

      <p v-if="data.gaps.length" class="panel p-2 text-xs" style="color: var(--accent)">
        ⚠ No priced recipe for skill {{ data.gaps.map(([a, b]) => (a === b ? a : `${a}–${b}`)).join(', ') }}.
        <span v-if="!opts.recipe_items">Try "Use bought recipes", or </span>scan more of the AH so every reagent has a price.
      </p>

      <section class="panel overflow-x-auto p-2" :style="{ opacity: loading ? 0.5 : 1 }">
        <table class="term-table">
          <thead><tr><th>Skill</th><th class="w-1/4">Range</th><th>Craft</th><th class="r">Times</th><th class="r">Cost</th></tr></thead>
          <tbody>
            <tr v-for="s in data.steps" :key="s.from">
              <td class="num whitespace-nowrap">{{ s.from }}–{{ s.to }}</td>
              <td>
                <div class="relative h-2 rounded-sm" style="background: var(--panel-2)">
                  <div class="absolute h-2 rounded-sm" :style="{ left: pct(s.from), width: `calc(${pct(s.to)} - ${pct(s.from)})`, background: 'var(--up)' }" />
                </div>
              </td>
              <td>
                <NuxtLink :to="`/item/${s.output_item_id}`" class="hover:underline">{{ s.output_name }}</NuxtLink>
                <span v-if="s.learn" class="ml-2 text-xs" style="color: var(--accent)">
                  needs {{ s.learn.name }}{{ s.learn.cost ? ` (${money(s.learn.cost)}, ${s.learn.source})` : ' (not on the AH)' }}</span>
                <span v-if="s.missing.length" class="ml-2 text-xs" style="color: var(--down)" :title="s.missing.join(', ')">⚠ unpriced reagent</span>
                <span v-else-if="s.estimated.length" class="ml-2 text-xs" style="color: var(--accent)" :title="s.estimated.join(', ')">≈ short supply</span>
              </td>
              <td class="r num">{{ s.crafts }}</td>
              <td class="r num">{{ money(s.cost) }}<span v-if="s.resale" class="block text-xs" style="color: var(--up)">−{{ money(s.resale) }} resale</span></td>
            </tr>
          </tbody>
        </table>
      </section>

      <section class="panel overflow-x-auto p-2">
        <div class="flex items-center justify-between px-1 pb-1">
          <h3 class="panel-title">Shopping list</h3>
          <TsmCopy :items="data.shopping.filter((i) => i.source === 'AH').map((i) => i.item_id)" label="Copy AH items for TSM" />
        </div>
        <table class="term-table">
          <thead><tr><th>Reagent</th><th class="r">Qty</th><th>Source</th><th class="r">Cost</th></tr></thead>
          <tbody>
            <tr v-for="i in data.shopping" :key="i.item_id">
              <td><NuxtLink :to="`/item/${i.item_id}`" class="hover:underline">{{ i.name }}</NuxtLink></td>
              <td class="r num">{{ i.qty }}</td>
              <td class="text-xs" style="color: var(--ink-2)">{{ i.source || 'no price' }}</td>
              <td class="r num">{{ money(i.cost) }}</td>
            </tr>
          </tbody>
        </table>
      </section>
      <p class="text-xs" style="color: var(--ink-2)">
        Times are the expected number of crafts (skill-ups get less likely as a recipe turns yellow and green). {{ data.note }}
        Enchanting and Mining aren't listed: enchanting levels mostly on gear enchants, mining on ore nodes.
      </p>
    </template>
  </main>
</template>
