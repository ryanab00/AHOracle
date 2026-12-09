<script setup>
import { onMounted, ref, watch } from 'vue'
import { useFactionStore } from '~/stores/faction'
import { useWatchlistStore } from '~/stores/watchlist'
import { ago, money } from '~/utils/format'
import Change from '~/components/Change.vue'
import Sparkline from '~/components/Sparkline.vue'
import TsmCopy from '~/components/TsmCopy.vue'

const faction = useFactionStore()
const wl = useWatchlistStore()
const quotes = ref([])
const newList = ref('')
const addText = ref('')
const addResults = ref([])
const message = ref('')
let timer = null

async function load() {
  if (!wl.items.length) { quotes.value = []; return }
  const res = await fetch(apiUrl('/v1/market/quotes', { faction: faction.current, items: wl.items.join(',') }))
  quotes.value = res.ok ? await res.json() : []
}

function search() {
  clearTimeout(timer)
  timer = setTimeout(async () => {
    const q = addText.value.trim()
    if (!q) { addResults.value = []; return }
    const res = await fetch(`${apiBase()}/v1/items/search?q=${encodeURIComponent(q)}&limit=6`)
    addResults.value = res.ok ? await res.json() : []
  }, 150)
}

function add(item) {
  wl.add(item.item_id)
  addText.value = ''
  addResults.value = []
  message.value = `Added ${item.item_name}.`
}

function createList() {
  if (wl.create(newList.value)) newList.value = ''
  else message.value = 'Pick a new, non-empty list name.'
}

onMounted(() => { wl.load(); load() })
watch([() => faction.current, () => wl.active, () => wl.items.join(',')], load)
</script>

<template>
  <main class="mx-auto max-w-6xl px-4 py-5 space-y-4">
    <div class="flex flex-wrap items-end justify-between gap-3">
      <div>
        <h2 class="text-lg font-semibold">Watchlists · {{ faction.current }}</h2>
        <p class="text-xs" style="color: var(--ink-2)">Saved in this browser. Add from here, an item page, or the command bar: <span class="num" style="color: var(--accent)">WL ADD &lt;item&gt;</span></p>
      </div>
      <div class="flex flex-wrap items-center gap-2">
        <div class="flex gap-1" role="tablist" aria-label="Lists">
          <button v-for="n in wl.names" :key="n" role="tab" :aria-selected="wl.active === n"
                  class="rounded px-2 py-1 text-xs"
                  :style="{ background: wl.active === n ? 'var(--panel-2)' : 'transparent', border: '1px solid var(--hairline)', color: wl.active === n ? 'var(--ink)' : 'var(--ink-2)' }"
                  @click="wl.setActive(n)">{{ n }} ({{ wl.lists[n].length }})</button>
        </div>
        <form class="flex gap-1" @submit.prevent="createList">
          <input v-model="newList" placeholder="New list" aria-label="New list name"
                 class="w-28 rounded px-2 py-1 text-xs" style="background: #000; border: 1px solid var(--hairline)" />
          <button class="rounded px-2 py-1 text-xs" style="border: 1px solid var(--hairline)">Create</button>
        </form>
        <TsmCopy :items="wl.items" />
      </div>
    </div>

    <section class="panel p-3">
      <div class="relative max-w-md">
        <input v-model="addText" placeholder="Add an item…" aria-label="Add an item to this list"
               class="w-full rounded px-2 py-1.5 text-sm" style="background: #000; border: 1px solid var(--hairline)"
               @input="search" @keydown.enter.prevent="addResults[0] && add(addResults[0])" />
        <ul v-if="addResults.length" class="absolute z-30 mt-1 w-full rounded py-1" style="background: var(--panel-2); border: 1px solid var(--hairline)">
          <li v-for="r in addResults" :key="r.item_id" class="cursor-pointer px-3 py-1 text-sm hover:brightness-150"
              @mousedown.prevent="add(r)">{{ r.item_name }} <span class="text-xs" style="color: var(--ink-2)">#{{ r.item_id }}</span></li>
        </ul>
      </div>
      <p v-if="message" class="mt-1 text-xs" style="color: var(--ink-2)">{{ message }}</p>

      <div class="mt-3 overflow-x-auto">
        <table class="term-table">
          <thead>
            <tr><th>Item</th><th class="r">Ask</th><th class="r">Market</th><th class="r">1d</th><th class="r">7d</th>
                <th class="r">Supply</th><th>30 days</th><th class="r">Updated</th><th><span class="sr-only">Remove</span></th></tr>
          </thead>
          <tbody>
            <tr v-for="q in quotes" :key="q.item_id">
              <td><NuxtLink :to="`/item/${q.item_id}`" class="hover:underline">{{ q.item_name }}</NuxtLink></td>
              <td class="r num">{{ money(q.ask) }}</td>
              <td class="r num" style="color: var(--ink-2)">{{ money(q.market) }}</td>
              <td class="r"><Change :value="q.change_1d" /></td>
              <td class="r"><Change :value="q.change_7d" /></td>
              <td class="r num">{{ q.supply ?? '—' }}</td>
              <td><Sparkline :points="q.spark" /></td>
              <td class="r text-xs" style="color: var(--ink-2)">{{ q.day ? ago(q.day) : '—' }}</td>
              <td class="r"><button class="text-xs hover:underline" style="color: var(--ink-2)" :aria-label="`Remove ${q.item_name}`" @click="wl.remove(q.item_id)">✕</button></td>
            </tr>
            <tr v-if="!quotes.length"><td colspan="9" style="color: var(--ink-2)">This list is empty.</td></tr>
          </tbody>
        </table>
      </div>
      <button v-if="wl.names.length > 1" class="mt-3 text-xs hover:underline" style="color: var(--down)" @click="wl.deleteList(wl.active)">
        Delete list "{{ wl.active }}"
      </button>
    </section>
  </main>
</template>
