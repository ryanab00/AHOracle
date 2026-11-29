<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useWatchlistStore } from '~/stores/watchlist'
import { INDEX_KEYS } from '~/utils/indices'

// Terminal-style command line: type an item name, or a function code, then
// Enter (<GO>). "/" or Ctrl+K focuses it from anywhere.
const COMMANDS = [
  { code: 'OV', names: ['OVERVIEW', 'HOME'], to: '/', desc: 'Market overview' },
  { code: 'MOV', names: ['MOVERS'], to: '/#movers', desc: 'Top gainers and losers' },
  { code: 'IDX', names: ['INDEX', 'INDICES'], to: '/indices', desc: 'Economy indices (IDX HERBS, IDX RAID…)' },
  { code: 'WL', names: ['WATCH', 'WATCHLIST'], to: '/watchlist', desc: 'Watchlists (WL ADD <item>)' },
  { code: 'AH', names: ['AUCTIONS', 'BROWSE'], to: '/auctions', desc: 'Browse the auction house' },
  { code: 'ARB', names: ['ARBITRAGE'], to: '/arbitrage', desc: 'Cross-faction arbitrage' },
  { code: 'CON', names: ['CONSUMES', 'CONSUMABLES'], to: '/consumables', desc: 'Raid consumable costs' },
  { code: 'PROF', names: ['PROFESSIONS', 'CRAFT'], to: '/professions', desc: 'Crafting profitability' },
  { code: 'UP', names: ['UPLOAD', 'CONTRIBUTE'], to: '/upload', desc: 'Upload your scan data' },
  { code: 'ASK', names: ['AI', 'ANALYST'], to: '/analyst', desc: 'Ask the AI analyst (ASK <question>)' },
  { code: 'HELP', names: ['H', '?'], to: null, desc: 'List commands' },
]

const router = useRouter()
const watchlist = useWatchlistStore()
const input = ref(null)
const text = ref('')
const items = ref([])
const open = ref(false)
const active = ref(0)
const toast = ref('')
let timer = null

function findCommand(word) {
  const w = word.toUpperCase()
  return COMMANDS.find((c) => c.code === w || c.names.includes(w))
}

const query = computed(() => text.value.replace(/\s*<?GO>?\s*$/i, '').trim())

const suggestions = computed(() => {
  const q = query.value.toUpperCase()
  const cmds = q === 'HELP' || q === 'H' || q === '?'
    ? COMMANDS
    : COMMANDS.filter((c) => q && (c.code.startsWith(q) || c.names.some((n) => n.startsWith(q))))
  return [
    ...cmds.map((c) => ({ kind: 'cmd', label: c.code, desc: c.desc, cmd: c })),
    ...items.value.map((i) => ({ kind: 'item', label: i.item_name, desc: `#${i.item_id}`, item: i })),
  ].slice(0, 10)
})

async function searchItems(q) {
  if (!q || findCommand(q.split(/\s+/)[0]) && q.split(/\s+/).length === 1) { items.value = []; return }
  const term = q.replace(/^WL\s+ADD\s+/i, '')
  try {
    const res = await fetch(`${apiBase()}/v1/items/search?q=${encodeURIComponent(term)}&limit=7`)
    items.value = res.ok ? await res.json() : []
  } catch { items.value = [] }
}

function onInput() {
  open.value = true
  active.value = 0
  clearTimeout(timer)
  timer = setTimeout(() => searchItems(query.value), 150)
}

function say(msg) {
  toast.value = msg
  setTimeout(() => { if (toast.value === msg) toast.value = '' }, 3500)
}

function close() {
  open.value = false
  text.value = ''
  items.value = []
  input.value?.blur()
}

async function run(choice) {
  const q = query.value
  const words = q.split(/\s+/)
  const cmd = findCommand(words[0] || '')

  // WL ADD <item>
  if (cmd?.code === 'WL' && words[1]?.toUpperCase() === 'ADD') {
    const term = words.slice(2).join(' ')
    if (!term) return say('Usage: WL ADD <item name or ID>')
    await searchItems(q)
    const hit = choice?.item || items.value[0]
    if (!hit) return say(`No item matches "${term}"`)
    watchlist.add(hit.item_id)
    say(`Added ${hit.item_name} to ${watchlist.active}`)
    return close()
  }
  // ASK <question>
  if (cmd?.code === 'ASK' && words.length > 1) {
    router.push({ path: '/analyst', query: { q: words.slice(1).join(' ') } })
    return close()
  }
  // IDX <key>
  if (cmd?.code === 'IDX' && words[1]) {
    const key = words[1].toLowerCase()
    if (INDEX_KEYS.includes(key)) { router.push(`/indices#${key}`); return close() }
  }
  if (choice?.kind === 'item') { router.push(`/item/${choice.item.item_id}`); return close() }
  const target = choice?.cmd || cmd
  if (target) {
    if (target.code === 'HELP') { text.value = 'HELP'; open.value = true; return }
    router.push(target.to)
    return close()
  }
  if (/^\d+$/.test(q)) { router.push(`/item/${q}`); return close() }
  if (items.value[0]) { router.push(`/item/${items.value[0].item_id}`); return close() }
  if (q) say(`Unknown command or item: "${q}". Type HELP.`)
}

function onKey(e) {
  const n = suggestions.value.length
  if (e.key === 'ArrowDown') { e.preventDefault(); active.value = n ? (active.value + 1) % n : 0 }
  else if (e.key === 'ArrowUp') { e.preventDefault(); active.value = n ? (active.value - 1 + n) % n : 0 }
  else if (e.key === 'Enter') { e.preventDefault(); run(open.value ? suggestions.value[active.value] : null) }
  else if (e.key === 'Escape') { close() }
}

function onBlur() { setTimeout(() => { open.value = false }, 150) }

function globalKey(e) {
  const typing = ['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement?.tagName)
  if ((e.key === '/' && !typing) || (e.key.toLowerCase() === 'k' && (e.ctrlKey || e.metaKey))) {
    e.preventDefault()
    input.value?.focus()
  }
}
onMounted(() => window.addEventListener('keydown', globalKey))
onBeforeUnmount(() => window.removeEventListener('keydown', globalKey))
</script>

<template>
  <div class="relative w-full max-w-xl">
    <div class="flex items-center rounded-md overflow-hidden" style="background: #000; border: 1px solid var(--accent)">
      <span class="num px-2 text-xs font-bold" style="color: var(--accent)">CMD&gt;</span>
      <input
        ref="input" v-model="text"
        class="num flex-1 bg-transparent py-1.5 text-sm uppercase outline-none placeholder:normal-case"
        style="color: var(--accent)"
        placeholder="Item name, or IDX · MOV · WL ADD <item> · HELP   ( / to focus )"
        aria-label="Command bar" autocomplete="off" spellcheck="false"
        @input="onInput" @keydown="onKey" @focus="open = !!text" @blur="onBlur"
      />
      <button class="num px-3 py-1.5 text-xs font-bold" style="background: var(--accent); color: #0b0b0b"
              @mousedown.prevent="run(open ? suggestions[active] : null)">GO</button>
    </div>

    <ul v-if="open && suggestions.length" class="absolute z-50 mt-1 w-full rounded-md py-1 shadow-xl"
        style="background: var(--panel-2); border: 1px solid var(--hairline)" role="listbox">
      <li v-for="(s, i) in suggestions" :key="s.kind + s.label + i" role="option" :aria-selected="i === active"
          class="flex cursor-pointer items-center justify-between px-3 py-1.5 text-sm"
          :style="{ background: i === active ? '#2c2c2c' : 'transparent' }"
          @mouseenter="active = i" @mousedown.prevent="run(s)">
        <span>
          <span v-if="s.kind === 'cmd'" class="num mr-2 font-bold" style="color: var(--accent)">{{ s.label }}</span>
          <span v-else>{{ s.label }}</span>
        </span>
        <span class="text-xs" style="color: var(--ink-2)">{{ s.desc }}</span>
      </li>
    </ul>
    <p v-if="toast" class="absolute mt-1 text-xs" style="color: var(--accent)">{{ toast }}</p>
  </div>
</template>
