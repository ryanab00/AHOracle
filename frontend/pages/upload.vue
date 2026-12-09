<script setup>
import { ref, computed, onMounted } from 'vue'
import { useRealmStore } from '~/stores/realm'
import { useAuthStore } from '~/stores/auth'

const realmStore = useRealmStore()
const auth = useAuthStore()
const me = ref(null)
const watcherKey = ref('')
const watcherKeyError = ref('')
const copied = ref(false)

const SUPPORTED = {
  'ahoracle.lua': 'AHOracle',
  'auctiondb.lua': 'AuctionDB (AHDB)',
  'aux-addon.lua': 'aux',
  'auctionator.lua': 'Auctionator',
}
const REPO = 'ryanab00/AHOracle'
const RELEASES_URL = `https://github.com/${REPO}/releases`
// The watcher and the addon are released separately, and GitHub's
// "latest/download" only follows one release, so look up the newest asset of
// each kind. Until (or unless) that answers, link to the releases page.
const watcher = ref({ url: `${RELEASES_URL}/latest/download/AHOracleWatcher.exe`, version: '' })
const addon = ref({ url: RELEASES_URL, version: '' })

const mustSignIn = computed(() => auth.configLoaded && !auth.keylessUploads && !auth.signedIn)

async function refreshMe() { me.value = await auth.me() }

async function makeWatcherKey() {
  watcherKeyError.value = ''
  copied.value = false
  try { watcherKey.value = await auth.watcherKey() } catch (e) { watcherKeyError.value = `Couldn't create a key (${e.message}). Try signing in again.` }
}

async function copyKey() {
  try { await navigator.clipboard.writeText(watcherKey.value); copied.value = true } catch { /* select it by hand */ }
}

async function signOut() {
  await auth.signOut()
  me.value = null
  watcherKey.value = ''
}

onMounted(async () => {
  auth.restore()
  auth.handleRedirect()
  auth.loadConfig()
  refreshMe()
  try {
    const res = await fetch(`https://api.github.com/repos/${REPO}/releases?per_page=30`)
    if (!res.ok) return
    const releases = (await res.json()).filter((r) => !r.draft && !r.prerelease)
    const newest = (match) => {
      for (const r of releases) {   // newest first
        const a = (r.assets || []).find((x) => match.test(x.name))
        if (a) return { url: a.browser_download_url, version: (r.tag_name || '').replace(/^\D+-v?/, '') }
      }
      return null
    }
    watcher.value = newest(/^AHOracleWatcher\.exe$/) || watcher.value
    addon.value = newest(/^AHOracle-[\d.]+\.zip$/) || addon.value
  } catch { /* offline or rate limited: keep the fallback links */ }
})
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
      headers: { 'Content-Type': 'application/octet-stream', ...(gzip ? { 'Content-Encoding': 'gzip' } : {}), ...auth.headers },
    })
    const data = await res.json().catch(() => ({}))
    if (!res.ok) {
      auth.dropIfRejected(res.status)
      const detail = typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail || data)
      Object.assign(u, { state: 'error', error: `${res.status}: ${detail}` })
      return
    }
    Object.assign(u, { state: 'done', results: data.results || [], note: data.note || '' })
    realmStore.load()   // a new realm may have appeared
    if (auth.signedIn) refreshMe()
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
  // With one scan a day most vanished auctions can't be told apart from expiries, so
  // count them as gone; "sold" only covers ones that vanished too fast to expire.
  return `${r.listings} listings · ${r.vanished ?? 0} gone since last scan (${r.sold} proven sold)`
}

const statusColor = { accepted: 'var(--up)', skipped: 'var(--ink-2)', rejected: 'var(--down)' }
</script>

<template>
  <main class="mx-auto max-w-4xl px-4 py-5 space-y-4">
    <div>
      <h2 class="text-lg font-semibold">Upload scan data</h2>
      <p class="text-sm max-w-3xl" style="color: var(--ink-2)">
        Contribute your auction house scans: they update prices for everyone on your realm.
        Files from AHOracle, AuctionDB (AHDB), aux and Auctionator all work.
      </p>
    </div>

    <section v-if="auth.error" class="panel p-3 text-sm" style="border-color: var(--down); color: var(--down)">
      {{ auth.error }}
    </section>

    <section v-if="auth.providers.length" class="panel p-4 space-y-3 text-sm">
      <template v-if="auth.signedIn">
        <div class="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h3 class="font-semibold">Signed in as {{ auth.name || 'you' }}</h3>
            <p style="color: var(--ink-2)">
              Your uploads are credited to this account<template v-if="me">
              · <span class="num">{{ me.scans_accepted }}</span> scans accepted so far</template>.
            </p>
          </div>
          <button class="rounded px-3 py-1.5 text-xs" style="border: 1px solid var(--hairline)" @click="signOut">Sign out</button>
        </div>
        <div class="space-y-2 pt-1" style="border-top: 1px solid var(--hairline)">
          <div class="flex flex-wrap items-center justify-between gap-3 pt-2">
            <p style="color: var(--ink-2)">Using the watcher? Give it an upload key so its uploads count as yours.</p>
            <button class="rounded px-3 py-1.5 text-xs font-bold whitespace-nowrap"
                    style="background: var(--panel-2); border: 1px solid var(--accent)" @click="makeWatcherKey">Create watcher key</button>
          </div>
          <p v-if="watcherKeyError" style="color: var(--down)">{{ watcherKeyError }}</p>
          <div v-if="watcherKey" class="space-y-1">
            <div class="flex flex-wrap items-center gap-2">
              <input :value="watcherKey" readonly class="num flex-1 rounded px-2 py-1 text-xs"
                     style="background: var(--panel-2); border: 1px solid var(--hairline); min-width: 0" @focus="$event.target.select()">
              <button class="rounded px-3 py-1 text-xs" style="border: 1px solid var(--hairline)" @click="copyKey">{{ copied ? 'Copied' : 'Copy' }}</button>
            </div>
            <p class="text-xs" style="color: var(--ink-2)">
              In the watcher, click <b>Upload key...</b> and paste it. This is shown once; create another any time.
            </p>
          </div>
        </div>
      </template>
      <template v-else>
        <div>
          <h3 class="font-semibold">Sign in to upload</h3>
          <p style="color: var(--ink-2)">
            {{ auth.keylessUploads ? 'Optional: signing in credits your uploads to you.' : 'Uploads need an account, which keeps bad data out.' }}
            We only see your {{ auth.providers.map((p) => p.label).join(' / ') }} name and ID: no email, no game account access.
          </p>
        </div>
        <div class="flex flex-wrap gap-2">
          <button v-for="p in auth.providers" :key="p.key" class="rounded px-3 py-1.5 text-xs font-bold"
                  :style="p.key === 'discord' ? 'background:#5865F2;color:#fff' : 'background:#148EFF;color:#fff'"
                  @click="auth.signIn(p.key)">Sign in with {{ p.label }}</button>
        </div>
      </template>
    </section>

    <section class="panel p-4 space-y-2 text-sm">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 class="font-semibold">Get the addon<span v-if="addon.version" class="num text-xs" style="color: var(--ink-2)"> v{{ addon.version }}</span></h3>
          <p style="color: var(--ink-2)">
            Scans the auction house, shows prices in tooltips, and records your recipes.
            Works on Classic Era, Anniversary realms and WoW Forever.
          </p>
        </div>
        <a :href="addon.url" class="rounded px-3 py-1.5 text-xs font-bold whitespace-nowrap"
           style="background: var(--panel-2); border: 1px solid var(--accent); color: var(--ink)">Download addon (.zip)</a>
      </div>
      <p class="text-xs" style="color: var(--ink-2)">
        Extract the zip into <span class="num" style="color: var(--ink)">World of Warcraft\_classic_era_\Interface\AddOns\</span>
        (or <span class="num">_anniversary_</span> / <span class="num">_forever_</span>), so you get an
        <span class="num">AddOns\AHOracle</span> folder, then restart the game. Type
        <span class="num" style="color: var(--ink)">/aho</span> in game to open it.
      </p>
    </section>

    <section class="panel p-4 space-y-2 text-sm" style="border-color: var(--accent)">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 class="font-semibold">Easiest: the AHOracle Watcher (Windows)<span v-if="watcher.version" class="num text-xs" style="color: var(--ink-2)"> v{{ watcher.version }}</span></h3>
          <p style="color: var(--ink-2)">
            Runs in the system tray and uploads every scan automatically, and keeps the addon's tooltip prices up to date.
            No Python needed.
          </p>
        </div>
        <a :href="watcher.url" class="rounded px-3 py-1.5 text-xs font-bold whitespace-nowrap"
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

      <p v-if="mustSignIn" class="rounded p-8 text-center text-sm" style="border: 2px dashed var(--hairline); color: var(--ink-2)">
        Sign in above to upload files.
      </p>
      <label v-else class="flex cursor-pointer flex-col items-center justify-center gap-2 rounded p-8 text-center text-sm"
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
