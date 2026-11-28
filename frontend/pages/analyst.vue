<script setup>
import { nextTick, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { marked } from 'marked'
import { useFactionStore } from '~/stores/faction'

const faction = useFactionStore()
const route = useRoute()

const STORAGE_KEY = 'ahoracle.analyst'
const SUGGESTIONS = [
  'How much would 40 Dreamfoil cost me right now?',
  'Should I craft or buy 5 Flask of the Titans?',
  'Which raid consumables are cheaper on the other faction?',
  "What's moving on the AH this week?",
  'How much does a night of raid consumables cost, and is it rising?',
]

// Each turn: { role: 'user' | 'assistant', content, tool_calls?, usage?, error? }
const turns = ref([])
const question = ref('')
const busy = ref(false)
const scroller = ref(null)

const TOOL_LABELS = {
  search_items: (i) => `Searched “${i.query}”`,
  get_quotes: (i) => `Quotes for ${i.item_ids?.length ?? 0} item(s)`,
  get_price_history: (i) => `${i.days || 30}-day history of #${i.item_id}`,
  get_buy_cost: (i) => `Cost to buy ${i.quantity} × #${i.item_id}`,
  compare_factions: (i) => `Compared factions for ${i.item_ids?.length ?? 0} item(s)`,
  get_movers: () => 'Checked movers',
  get_index: (i) => `${i.key} index`,
  get_craft_cost: (i) => `Craft cost of ${i.quantity || 1} × #${i.item_id}`,
  get_market_overview: () => 'Market overview',
}
const toolLabel = (c) => (TOOL_LABELS[c.name] || (() => c.name))(c.input || {})

// Model output is escaped before markdown rendering, so no HTML from a response reaches the page.
function render(md) {
  const escaped = md.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  return marked.parse(escaped, { gfm: true, breaks: true })
}

function save() {
  try { sessionStorage.setItem(STORAGE_KEY, JSON.stringify(turns.value.slice(-20))) } catch {}
}

async function scrollDown() {
  await nextTick()
  scroller.value?.scrollTo({ top: scroller.value.scrollHeight, behavior: 'smooth' })
}

async function send(text) {
  const q = (text ?? question.value).trim()
  if (!q || busy.value) return
  const history = turns.value.filter((t) => !t.error).map(({ role, content }) => ({ role, content }))
  turns.value.push({ role: 'user', content: q })
  question.value = ''
  busy.value = true
  scrollDown()
  try {
    const res = await fetch(apiUrl('/v1/analyst'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ question: q, faction: faction.current, history }),
    })
    const data = await res.json().catch(() => ({}))
    if (!res.ok) throw new Error(data.detail?.[0]?.msg || data.detail || `Request failed (${res.status})`)
    turns.value.push({ role: 'assistant', content: data.answer, tool_calls: data.tool_calls, usage: data.usage })
  } catch (e) {
    turns.value.push({ role: 'assistant', content: String(e.message || e), error: true })
  } finally {
    busy.value = false
    save()
    scrollDown()
  }
}

function clearChat() {
  turns.value = []
  save()
}

onMounted(() => {
  try { turns.value = JSON.parse(sessionStorage.getItem(STORAGE_KEY) || '[]') } catch {}
  if (route.query.q) send(String(route.query.q))
  scrollDown()
})
</script>

<template>
  <main class="mx-auto flex max-w-4xl flex-col px-4 py-5" style="height: calc(100vh - 92px)">
    <div class="flex items-baseline justify-between">
      <div>
        <h2 class="text-lg font-semibold">Analyst</h2>
        <p class="text-xs" style="color: var(--ink-2)">
          Ask about prices, crafting, and buy/sell decisions on this realm ({{ faction.current }}).
          Answers come from Claude using the same data as the terminal; check the tools it used under each answer.
        </p>
      </div>
      <button v-if="turns.length" class="text-xs hover:underline" style="color: var(--ink-2)" @click="clearChat">Clear</button>
    </div>

    <div ref="scroller" class="mt-3 flex-1 space-y-4 overflow-y-auto pr-1" aria-live="polite">
      <div v-if="!turns.length" class="panel p-4">
        <p class="panel-title">Try asking</p>
        <ul class="mt-2 space-y-1">
          <li v-for="s in SUGGESTIONS" :key="s">
            <button class="text-left text-sm hover:underline" style="color: var(--series-1)" @click="send(s)">{{ s }}</button>
          </li>
        </ul>
      </div>

      <div v-for="(t, i) in turns" :key="i" :class="t.role === 'user' ? 'flex justify-end' : ''">
        <div v-if="t.role === 'user'" class="max-w-[85%] rounded-lg px-3 py-2 text-sm" style="background: var(--panel-2)">
          {{ t.content }}
        </div>
        <div v-else class="panel max-w-full p-3">
          <div v-if="t.tool_calls?.length" class="mb-2 flex flex-wrap gap-1">
            <span v-for="(c, j) in t.tool_calls" :key="j" class="num rounded px-1.5 py-0.5 text-[11px]"
                  :style="{ border: '1px solid var(--hairline)', color: c.ok ? 'var(--ink-2)' : 'var(--down)' }"
                  :title="JSON.stringify(c.input)">
              {{ c.ok ? '⚙' : '✕' }} {{ toolLabel(c) }}
            </span>
          </div>
          <p v-if="t.error" class="text-sm" style="color: var(--down)">⚠ {{ t.content }}</p>
          <div v-else class="analyst-md text-sm leading-relaxed" v-html="render(t.content)" />
        </div>
      </div>

      <div v-if="busy" class="panel p-3 text-sm" style="color: var(--ink-2)">
        <span class="num" style="color: var(--accent)">●</span> Analyzing the market…
      </div>
    </div>

    <form class="mt-3 flex gap-2" @submit.prevent="send()">
      <input v-model="question" :disabled="busy" maxlength="2000" aria-label="Ask the analyst"
             placeholder="e.g. Is it cheaper to craft Greater Fire Protection Potions or buy them?"
             class="flex-1 rounded px-3 py-2 text-sm" style="background: #000; border: 1px solid var(--hairline)" />
      <button :disabled="busy || !question.trim()" class="rounded px-4 py-2 text-sm font-bold disabled:opacity-40"
              style="background: var(--accent); color: #0b0b0b">Ask</button>
    </form>
  </main>
</template>

<style>
.analyst-md p { margin: 0.4rem 0; }
.analyst-md ul, .analyst-md ol { margin: 0.4rem 0 0.4rem 1.2rem; list-style: disc; }
.analyst-md ol { list-style: decimal; }
.analyst-md strong { color: var(--ink); }
.analyst-md code { font-family: ui-monospace, Consolas, monospace; font-size: 0.85em; }
.analyst-md table { width: 100%; margin: 0.5rem 0; font-size: 0.85em; border-collapse: collapse; display: block; overflow-x: auto; }
.analyst-md th { text-align: left; color: var(--ink-2); font-weight: 500; border-bottom: 1px solid var(--grid); padding: 0.3rem 0.5rem; }
.analyst-md td { border-bottom: 1px solid #222; padding: 0.3rem 0.5rem; font-variant-numeric: tabular-nums; }
</style>
