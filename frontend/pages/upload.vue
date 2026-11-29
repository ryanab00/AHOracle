<script setup>
import { ref } from 'vue'
import { useRealmStore } from '~/stores/realm'

const realmStore = useRealmStore()

const SUPPORTED = {
  'ahoracle.lua': 'AHOracle',
  'auctiondb.lua': 'AuctionDB (AHDB)',
  'aux-addon.lua': 'aux',
  'auctionator.lua': 'Auctionator',
}
const RELEASES_URL = 'https://github.com/ryanab00/AHOracle/releases'
const WATCHER_URL = `${RELEASES_URL}/latest/download/AHOracleWatcher.exe`
// Vercel's request limit is 4.5 MB; files are gzipped in the browser first.
const MAX_SEND_BYTES = 4.4 * 1024 * 1024

const region = ref('US')
const realm = ref('')
const dragging = ref(false)
const uploads = ref([])   // { name, size, state: 'sending'|'done'|'error', error, results, note }

function mb(n) { return `${(n / 1024 / 1024).toFixed(n < 1024 * 1024 ? 2 : 1)} MB` }

async function compress(file) {
  if (typeof CompressionStream === 'undefined') return { body: file, gzip: false }
  const stream = file.stream().pipeThrough(new CompressionStream('gzip'))
  return { body: await new Response(stream).blob(), gzip: true }
}

async function send(file) {
  const entry = ref({ name: file.name, size: file.size, state: 'sending', results: [], note: '', error: '' })
  uploads.value.unshift(entry.value)
  const u = uploads.value[0]
  if (!SUPPORTED[file.name.toLowerCase()]) {
    Object.assign(u, { state: 'error', error: `Not a supported file. Upload one of: ${Object.keys(SUPPORTED).map((k) => k.replace(/^./, (c) => c.toUpperCase())).join(', ')}` })
    return
  }
  try {
    const { body, gzip } = await compress(file)
    if (body.size > MAX_SEND_BYTES) {
      Object.assign(u, { state: 'error', error: `Too big to upload from the browser (${mb(body.size)} compressed, limit 4.4 MB). AuctionDB keeps its whole history in one file; use the AHOracle Watcher (download above), which uploads in small pieces.` })
      return
    }
    const qs = new URLSearchParams({ filename: file.name, region: region.value })
    if (realm.value.trim()) qs.set('realm', realm.value.trim())
    const res = await fetch(`${apiBase()}/v1/upload?${qs}`, {
      method: 'POST',
      body,
      headers: { 'Content-Type': 'application/octet-stream', ...(gzip ? { 'Content-Encoding': 'gzip' } : {}) },
    })
    const data = await res.json().catch(() => ({}))
    if (!res.ok) {
      const detail = typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail || data)
      Object.assign(u, { state: 'error', error: `${res.status}: ${detail}` })
      return
    }
    Object.assign(u, { state: 'done', results: data.results || [], note: data.note || '' })
    realmStore.load()   // a new realm may have appeared
  } catch (e) {
    Object.assign(u, { state: 'error', error: `Upload failed: ${e.message}` })
  }
}

function onFiles(list) {
  dragging.value = false
  for (const f of Array.from(list || [])) send(f)
}

function summary(r) {
  if (r.status !== 'accepted') return r.reason || r.status
  if (r.kind === 'recipes') return `${r.recipes} recipes (${r.new} new) for ${r.flavor}`
  if (r.observations !== undefined || r.written !== undefined) return `${r.written} daily prices from ${r.source}`
  return `${r.listings} listings · ${r.sold} sold · ${r.relisted} relisted`
}

const statusColor = { accepted: 'var(--up)', skipped: 'var(--ink-2)', rejected: 'var(--down)' }
</script>

<template>
  <main class="mx-auto max-w-4xl px-4 py-5 space-y-4">
    <div>
      <h2 class="text-lg font-semibold">Upload scan data</h2>
      <p class="text-sm max-w-3xl" style="color: var(--ink-2)">
        Contribute your auction house scans: they update prices for everyone on your realm. No account or key needed.
        Files from AHOracle, AuctionDB (AHDB), aux and Auctionator all work.
      </p>
    </div>

    <section class="panel p-4 space-y-2 text-sm" style="border-color: var(--accent)">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 class="font-semibold">Easiest: the AHOracle Watcher (Windows)</h3>
          <p style="color: var(--ink-2)">
            Runs in the system tray and uploads every scan automatically, and keeps the addon's tooltip prices up to date.
            No Python or account needed.
          </p>
        </div>
        <a :href="WATCHER_URL" class="rounded px-3 py-1.5 text-xs font-bold whitespace-nowrap"
           style="background: var(--accent); color: #0b0b0b">Download AHOracleWatcher.exe</a>
      </div>
      <p class="text-xs" style="color: var(--ink-2)">
        Windows may say "Windows protected your PC" because the app isn't code-signed: click <b>More info → Run anyway</b>.
        Source, release notes and checksum: <a :href="RELEASES_URL" class="underline">GitHub releases</a>.
      </p>
    </section>

    <p class="text-xs" style="color: var(--ink-2)">Or upload a file by hand:</p>

    <section class="panel p-4 space-y-3 text-sm">
      <h3 class="panel-title">1 · Scan in game</h3>
      <p style="color: var(--ink-2)">
        At an auction house, scan with your addon (AHOracle: <span class="num" style="color: var(--ink)">/aho scan</span>).
        WoW only writes the data to disk when you <span class="num" style="color: var(--ink)">/reload</span> or log out, so do that next.
      </p>
      <h3 class="panel-title pt-1">2 · Find the file</h3>
      <p style="color: var(--ink-2)">In your WoW folder, for the game version you play:</p>
      <pre class="num overflow-x-auto rounded p-2 text-xs" style="background: var(--panel-2)">World of Warcraft\_classic_era_\WTF\Account\&lt;ACCOUNT&gt;\SavedVariables\AHOracle.lua
World of Warcraft\_anniversary_\WTF\Account\&lt;ACCOUNT&gt;\SavedVariables\...
World of Warcraft\_forever_\WTF\Account\&lt;ACCOUNT&gt;\SavedVariables\...</pre>
      <p style="color: var(--ink-2)">
        Use the file named after your addon: {{ Object.values(SUPPORTED).join(', ') }}
        (<span class="num">AHOracle.lua</span>, <span class="num">AuctionDB.lua</span>, <span class="num">aux-addon.lua</span>, <span class="num">Auctionator.lua</span>).
      </p>
    </section>

    <section class="panel p-4 space-y-3">
      <h3 class="panel-title">3 · Upload</h3>
      <div class="flex flex-wrap items-end gap-3 text-sm">
        <label class="flex flex-col gap-1">
          <span class="text-xs" style="color: var(--ink-2)">Region</span>
          <select v-model="region" class="rounded px-2 py-1" style="background: var(--panel-2); border: 1px solid var(--hairline)">
            <option v-for="r in ['US', 'EU', 'KR', 'TW', 'CN']" :key="r" :value="r">{{ r }}</option>
          </select>
        </label>
        <label class="flex flex-col gap-1">
          <span class="text-xs" style="color: var(--ink-2)">Realm (only needed for aux and Auctionator files)</span>
          <input v-model="realm" placeholder="e.g. Doomhowl" class="rounded px-2 py-1"
                 style="background: var(--panel-2); border: 1px solid var(--hairline); min-width: 14rem">
        </label>
      </div>

      <label class="flex cursor-pointer flex-col items-center justify-center gap-2 rounded p-8 text-center text-sm"
             :style="{ border: `2px dashed ${dragging ? 'var(--accent)' : 'var(--hairline)'}`, background: dragging ? 'var(--panel-2)' : 'transparent' }"
             @dragover.prevent="dragging = true" @dragleave.prevent="dragging = false" @drop.prevent="onFiles($event.dataTransfer.files)">
        <span class="font-semibold">Drop files here, or click to choose</span>
        <span class="text-xs" style="color: var(--ink-2)">Several at once is fine. Files are compressed in your browser before sending.</span>
        <input type="file" accept=".lua" multiple class="hidden" @change="onFiles($event.target.files); $event.target.value = ''">
      </label>
    </section>

    <section v-for="(u, i) in uploads" :key="i" class="panel p-4 space-y-2">
      <div class="flex items-baseline justify-between gap-2">
        <h3 class="font-semibold">{{ u.name }} <span class="num text-xs" style="color: var(--ink-2)">{{ mb(u.size) }}</span></h3>
        <span class="text-xs" :style="{ color: u.state === 'error' ? 'var(--down)' : u.state === 'done' ? 'var(--up)' : 'var(--ink-2)' }">
          {{ u.state === 'sending' ? 'Uploading…' : u.state === 'done' ? 'Done' : 'Failed' }}
        </span>
      </div>
      <p v-if="u.error" class="text-sm" style="color: var(--down)">{{ u.error }}</p>
      <p v-if="u.note" class="text-sm" style="color: var(--ink-2)">{{ u.note }}</p>
      <div v-if="u.results.length" class="overflow-x-auto">
        <table class="term-table">
          <thead><tr><th>Realm</th><th>Faction</th><th>Status</th><th>Details</th></tr></thead>
          <tbody>
            <tr v-for="(r, j) in u.results" :key="j">
              <td>{{ r.realm || '—' }}</td>
              <td>{{ r.faction || (r.kind === 'recipes' ? 'Recipes' : '—') }}</td>
              <td :style="{ color: statusColor[r.status] }">{{ r.status }}</td>
              <td style="color: var(--ink-2)">{{ summary(r) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </main>
</template>
