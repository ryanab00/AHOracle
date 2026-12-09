<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useFactionStore } from '~/stores/faction'
import { money } from '~/utils/format'
import TsmCopy from '~/components/TsmCopy.vue'

const faction = useFactionStore()
const PER_PAGE = 50
const QUALITIES = ['Poor', 'Common', 'Uncommon', 'Rare', 'Epic', 'Legendary']
// In-game item quality colors.
const QUALITY_COLOR = { Poor: '#9d9d9d', Common: '#ffffff', Uncommon: '#1eff00', Rare: '#0070dd', Epic: '#a335ee', Legendary: '#ff8000' }

const filters = reactive({ q: '', item_class: '', item_subclass: '', quality: [], min_level: '', max_level: '', min_gold: '', max_gold: '' })
const sort = ref({ key: 'listings', order: 'desc' })
const page = ref(1)
const data = ref({ items: [], total: 0 })
const categories = ref([])
const loading = ref(true)
const error = ref('')

const subclasses = computed(() => categories.value.find((c) => c.name === filters.item_class)?.subclasses || [])
const pages = computed(() => Math.max(1, Math.ceil(data.value.total / PER_PAGE)))
const copper = (g) => (g === '' || g === null ? undefined : Math.round(Number(g) * 10000))

async function load() {
  loading.value = true
  error.value = ''
  try {
    const res = await fetch(apiUrl('/auctions', {
      faction: faction.current, page: page.value, per_page: PER_PAGE, q: filters.q.trim(),
      item_class: filters.item_class, item_subclass: filters.item_subclass, quality: filters.quality.join(','),
      min_level: filters.min_level, max_level: filters.max_level,
      min_price: copper(filters.min_gold), max_price: copper(filters.max_gold),
      sort: sort.value.key, order: sort.value.order,
    }))
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    data.value = await res.json()
  } catch (e) {
    error.value = `Couldn't load the auction house (${e.message}).`
  } finally {
    loading.value = false
  }
}

async function loadCategories() {
  try {
    const res = await fetch(apiUrl('/auctions/categories', { faction: faction.current }))
    categories.value = res.ok ? await res.json() : []
  } catch { categories.value = [] }
}

function sortBy(key) {
  sort.value = sort.value.key === key
    ? { key, order: sort.value.order === 'asc' ? 'desc' : 'asc' }
    : { key, order: key === 'name' || key === 'price' || key === 'level' ? 'asc' : 'desc' }
}
function arrow(key) { return sort.value.key === key ? (sort.value.order === 'asc' ? ' ▲' : ' ▼') : '' }
function toggleQuality(q) {
  filters.quality = filters.quality.includes(q) ? filters.quality.filter((x) => x !== q) : [...filters.quality, q]
}
function pickClass(name) {
  filters.item_class = filters.item_class === name ? '' : name
  filters.item_subclass = ''
}
function reset() {
  Object.assign(filters, { q: '', item_class: '', item_subclass: '', quality: [], min_level: '', max_level: '', min_gold: '', max_gold: '' })
}

let timer = null
watch(filters, () => { clearTimeout(timer); timer = setTimeout(() => { page.value = 1; load() }, 250) }, { deep: true })
watch([sort, page], load)
watch(() => faction.current, () => { page.value = 1; loadCategories(); load() })
onMounted(() => { loadCategories(); load() })

const inputStyle = 'background: #000; border: 1px solid var(--hairline); color: var(--ink)'
</script>

<template>
  <main class="mx-auto max-w-6xl px-4 py-5">
    <div class="mb-3 flex flex-wrap items-end justify-between gap-3">
      <div>
        <h2 class="text-lg font-semibold">{{ faction.current }} auction house</h2>
        <p class="text-xs" style="color: var(--ink-2)">
          Every item listed in the latest scan, one row per item. Prices are per unit.
        </p>
      </div>
      <input v-model="filters.q" type="search" placeholder="Search name or item ID…" aria-label="Search"
             class="w-full rounded px-3 py-1.5 text-sm sm:w-72" :style="inputStyle" />
    </div>

    <div class="grid grid-cols-1 gap-3 md:grid-cols-[200px_1fr]">
      <!-- Categories, like the in-game browser -->
      <nav class="panel max-h-[70vh] overflow-y-auto p-2 text-sm" aria-label="Categories">
        <button class="block w-full rounded px-2 py-1 text-left" :aria-pressed="!filters.item_class"
                :style="{ background: !filters.item_class ? 'var(--panel-2)' : 'transparent' }" @click="pickClass('')">All items</button>
        <template v-for="c in categories" :key="c.name">
          <button class="flex w-full justify-between rounded px-2 py-1 text-left" :aria-pressed="filters.item_class === c.name"
                  :style="{ background: filters.item_class === c.name && !filters.item_subclass ? 'var(--panel-2)' : 'transparent' }"
                  @click="pickClass(c.name)">
            <span>{{ c.name }}</span><span class="num text-xs" style="color: var(--ink-2)">{{ c.items }}</span>
          </button>
          <template v-if="filters.item_class === c.name">
            <button v-for="s in c.subclasses" :key="s.name" class="flex w-full justify-between rounded py-0.5 pl-5 pr-2 text-left text-xs"
                    :aria-pressed="filters.item_subclass === s.name"
                    :style="{ background: filters.item_subclass === s.name ? 'var(--panel-2)' : 'transparent', color: filters.item_subclass === s.name ? 'var(--ink)' : 'var(--ink-2)' }"
                    @click="filters.item_subclass = filters.item_subclass === s.name ? '' : s.name">
              <span>{{ s.name }}</span><span class="num">{{ s.items }}</span>
            </button>
          </template>
        </template>
        <p v-if="!categories.length" class="px-2 py-1 text-xs" style="color: var(--ink-2)">
          Categories appear once this AH is scanned with addon 1.7 or newer.
        </p>
      </nav>

      <div class="min-w-0 space-y-2">
        <!-- Filters -->
        <div class="panel flex flex-wrap items-center gap-x-4 gap-y-2 p-2 text-xs" style="color: var(--ink-2)">
          <div class="flex flex-wrap gap-1" role="group" aria-label="Quality">
            <button v-for="q in QUALITIES" :key="q" class="rounded px-2 py-0.5" :aria-pressed="filters.quality.includes(q)"
                    :style="{ border: '1px solid ' + (filters.quality.includes(q) ? QUALITY_COLOR[q] : 'var(--hairline)'), color: QUALITY_COLOR[q] }"
                    @click="toggleQuality(q)">{{ q }}</button>
          </div>
          <label class="flex items-center gap-1">Level
            <input v-model="filters.min_level" type="number" min="0" max="60" placeholder="min" class="num w-14 rounded px-1 py-0.5" :style="inputStyle" />–
            <input v-model="filters.max_level" type="number" min="0" max="60" placeholder="max" class="num w-14 rounded px-1 py-0.5" :style="inputStyle" />
          </label>
          <label class="flex items-center gap-1">Price (gold)
            <input v-model="filters.min_gold" type="number" min="0" step="0.01" placeholder="min" class="num w-16 rounded px-1 py-0.5" :style="inputStyle" />–
            <input v-model="filters.max_gold" type="number" min="0" step="0.01" placeholder="max" class="num w-16 rounded px-1 py-0.5" :style="inputStyle" />
          </label>
          <button class="ml-auto hover:underline" @click="reset">Clear filters</button>
        </div>

        <p v-if="error" style="color: var(--down)">{{ error }}</p>
        <div class="panel overflow-x-auto p-2" :style="{ opacity: loading ? 0.5 : 1 }">
          <table class="term-table">
            <thead>
              <tr>
                <th><button @click="sortBy('name')">Item{{ arrow('name') }}</button></th>
                <th class="r"><button @click="sortBy('level')">Lvl{{ arrow('level') }}</button></th>
                <th>Type</th>
                <th class="r"><button @click="sortBy('quantity')">Available{{ arrow('quantity') }}</button></th>
                <th class="r"><button @click="sortBy('listings')">Listings{{ arrow('listings') }}</button></th>
                <th class="r"><button @click="sortBy('price')">Lowest buyout{{ arrow('price') }}</button></th>
                <th class="r">Highest</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="r in data.items" :key="r.item_id">
                <td>
                  <NuxtLink :to="`/item/${r.item_id}`" class="hover:underline" :style="{ color: QUALITY_COLOR[r.quality] || 'var(--ink)' }">{{ r.item_name }}</NuxtLink>
                </td>
                <td class="r num">{{ r.required_level || '' }}</td>
                <td class="text-xs" style="color: var(--ink-2)">{{ r.item_subclass || r.item_class || '' }}</td>
                <td class="r num">{{ r.total_quantity }}</td>
                <td class="r num">{{ r.num_listings }}</td>
                <td class="r num">{{ money(r.min_price) }}</td>
                <td class="r num" style="color: var(--ink-2)">{{ money(r.max_price) }}</td>
              </tr>
              <tr v-if="!loading && !data.items.length"><td colspan="7" style="color: var(--ink-2)">No items match.</td></tr>
            </tbody>
          </table>
        </div>

        <div class="flex items-center justify-between text-xs" style="color: var(--ink-2)">
          <span class="flex items-center gap-2"><span class="num">{{ data.total.toLocaleString() }} items</span>
            <TsmCopy :items="data.items.map((r) => r.item_id)" label="Copy this page for TSM" /></span>
          <div class="flex items-center gap-2">
            <button class="rounded px-2 py-1 disabled:opacity-40" style="border: 1px solid var(--hairline)" :disabled="page <= 1" @click="page--">Prev</button>
            <span class="num">Page {{ page }} / {{ pages }}</span>
            <button class="rounded px-2 py-1 disabled:opacity-40" style="border: 1px solid var(--hairline)" :disabled="page >= pages" @click="page++">Next</button>
          </div>
        </div>
      </div>
    </div>
  </main>
</template>
