<script setup>
import { computed, onMounted, ref } from 'vue'
import { ago, dayLabel } from '~/utils/format'

const data = ref(null)
const loading = ref(true)
const error = ref('')

async function load() {
  loading.value = true
  error.value = ''
  try {
    const res = await fetch(apiUrl('/v1/market/health'))
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    data.value = await res.json()
  } catch (e) {
    error.value = `Couldn't load data health (${e.message}).`
  } finally {
    loading.value = false
  }
}
onMounted(load)

const STATUS = {
  fresh: { label: 'Fresh', color: 'var(--up)', note: 'scanned in the last day' },
  stale: { label: 'Stale', color: 'var(--accent)', note: 'more than a day old' },
  old: { label: 'Old', color: 'var(--down)', note: 'more than 3 days old' },
  none: { label: 'No data', color: 'var(--ink-2)', note: 'never scanned' },
}
// One cell per day of the window, oldest first.
const days = computed(() => {
  if (!data.value) return []
  return Array.from({ length: data.value.window_days }, (_, i) => data.value.since + i * 86400)
})
function cell(f, d) {
  if (f.scan_days.includes(d)) return 'scan'
  if (f.price_point_days.includes(d)) return 'points'
  return ''
}
</script>

<template>
  <main class="mx-auto max-w-6xl px-4 py-5 space-y-4">
    <div>
      <h2 class="text-lg font-semibold">Data health<span v-if="data" class="font-normal" style="color: var(--ink-2)"> · {{ data.realm.name }}</span></h2>
      <p class="max-w-2xl text-xs" style="color: var(--ink-2)">
        Everything on this site comes from players' scans. One full scan of each faction's auction house a day keeps
        prices, trends and the Darkmoon Faire comparison current. Here's how fresh each one is, and what to scan next.
      </p>
    </div>
    <p v-if="error" style="color: var(--down)">{{ error }}</p>

    <section v-if="data?.suggestions.length" class="panel p-3" aria-label="Scan suggestions">
      <h3 class="panel-title">What to scan next</h3>
      <ul class="mt-2 space-y-1 text-sm">
        <li v-for="(s, i) in data.suggestions" :key="i" class="flex gap-2">
          <span :style="{ color: s.priority === 1 ? 'var(--down)' : s.priority === 2 ? 'var(--accent)' : 'var(--ink-2)' }">●</span>
          <span>{{ s.text }}</span>
        </li>
      </ul>
      <p class="mt-2 text-xs" style="color: var(--ink-2)">
        In game: open the auction house, click <b>Scan</b> in the AHOracle window, then <code>/reload</code>. The AHOracle Watcher
        uploads it (or drop the file on the <NuxtLink to="/upload" class="underline">Upload</NuxtLink> page).
      </p>
    </section>
    <p v-else-if="data" class="panel p-3 text-sm" style="color: var(--up)">All scanned factions are fresh. Nothing to scan right now.</p>

    <div v-if="data" class="grid grid-cols-1 gap-3 md:grid-cols-3" :style="{ opacity: loading ? 0.5 : 1 }">
      <section v-for="f in data.factions" :key="f.faction" class="panel p-3 space-y-2">
        <div class="flex items-baseline justify-between">
          <h3 class="font-semibold" :title="f.faction === 'Neutral' ? 'Booty Bay, Gadgetzan and Everlook' : ''">{{ f.faction }}</h3>
          <span class="rounded px-1.5 text-xs font-bold" :style="{ border: `1px solid ${STATUS[f.status].color}`, color: STATUS[f.status].color }"
                :title="STATUS[f.status].note">{{ STATUS[f.status].label }}</span>
        </div>
        <dl class="grid grid-cols-2 gap-x-3 gap-y-0.5 text-xs">
          <dt style="color: var(--ink-2)">Last full scan</dt><dd class="num text-right">{{ ago(f.last_scan) }}</dd>
          <dt style="color: var(--ink-2)">Listings · items</dt><dd class="num text-right">{{ f.listings.toLocaleString() }} · {{ f.items.toLocaleString() }}</dd>
          <dt style="color: var(--ink-2)">Scans, last {{ data.window_days }} days</dt><dd class="num text-right">{{ f.scans }} on {{ f.scan_days.length }} days</dd>
          <dt style="color: var(--ink-2)">Scanners</dt><dd class="num text-right">{{ f.contributors || '—' }}</dd>
          <dt style="color: var(--ink-2)">Items with category</dt>
          <dd class="num text-right">{{ f.items ? Math.round(f.items_with_info / f.items * 100) + '%' : '—' }}</dd>
        </dl>
        <div>
          <div class="flex gap-px" role="img" :aria-label="`${f.faction}: scanned on ${f.scan_days.length} of the last ${data.window_days} days`">
            <span v-for="d in days" :key="d" class="h-4 flex-1 rounded-sm"
                  :title="`${dayLabel(d)}: ${cell(f, d) === 'scan' ? 'full scan' : cell(f, d) === 'points' ? 'prices from browsing / other addons' : 'no data'}`"
                  :style="{ background: cell(f, d) === 'scan' ? 'var(--up)' : cell(f, d) === 'points' ? 'color-mix(in srgb, var(--up) 35%, transparent)' : 'var(--panel-2)' }" />
          </div>
          <div class="mt-0.5 flex justify-between text-[10px]" style="color: var(--ink-2)">
            <span>{{ dayLabel(data.since) }}</span><span>today</span>
          </div>
        </div>
      </section>
    </div>
    <p v-if="data" class="text-xs" style="color: var(--ink-2)">
      Green: a full scan that day. Faint: prices only (captured while browsing, or from aux / Auctionator).
      <span v-if="data.addon_versions.length">Addon versions seen: {{ data.addon_versions.join(', ') }}.</span>
    </p>
  </main>
</template>
