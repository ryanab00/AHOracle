import { defineStore } from 'pinia'

// Sign-in for uploads. The API redirects back with the upload key in the URL
// fragment (never sent to a server); we keep it in localStorage and send it
// as X-API-Key. The nonce stops someone signing a visitor into their account.
const KEY = 'ahoracle.auth'
const NONCE_KEY = 'ahoracle.auth.nonce'

function store(get, set) {
  try { return set === undefined ? get() : set() } catch { return null }
}

function randomNonce() {
  const b = new Uint8Array(18)
  crypto.getRandomValues(b)
  return btoa(String.fromCharCode(...b)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
}

export const useAuthStore = defineStore('auth', {
  state: () => ({
    key: '',
    name: '',
    providers: [],        // [{ key, label }] from /v1/auth/config
    keylessUploads: true,
    configLoaded: false,
    error: '',
  }),
  getters: {
    signedIn: (s) => !!s.key,
    headers: (s) => (s.key ? { 'X-API-Key': s.key } : {}),
  },
  actions: {
    restore() {
      const saved = store(() => JSON.parse(localStorage.getItem(KEY) || 'null'))
      if (saved?.key) Object.assign(this, { key: saved.key, name: saved.name || '' })
    },
    save() {
      store(null, () => (this.key
        ? localStorage.setItem(KEY, JSON.stringify({ key: this.key, name: this.name }))
        : localStorage.removeItem(KEY)))
    },
    async loadConfig() {
      try {
        const res = await fetch(`${apiBase()}/v1/auth/config`)
        if (res.ok) {
          const cfg = await res.json()
          this.providers = cfg.providers || []
          this.keylessUploads = !!cfg.keyless_uploads
        }
      } catch { /* API down: keep defaults */ }
      this.configLoaded = true
    },
    signIn(provider) {
      const nonce = randomNonce()
      store(null, () => sessionStorage.setItem(NONCE_KEY, nonce))
      const qs = new URLSearchParams({ nonce, next: window.location.pathname })
      window.location.href = `${apiBase()}/v1/auth/${provider}/login?${qs}`
    },
    // Call on page load: picks up #aho_key=... or #auth_error=... from the redirect.
    handleRedirect() {
      const hash = window.location.hash.slice(1)
      if (!hash.includes('aho_key=') && !hash.includes('auth_error=')) return
      const p = new URLSearchParams(hash)
      history.replaceState(null, '', window.location.pathname + window.location.search)
      const expected = store(() => sessionStorage.getItem(NONCE_KEY))
      store(null, () => sessionStorage.removeItem(NONCE_KEY))
      if (p.get('auth_error')) {
        this.error = p.get('auth_error')
      } else if (!expected || p.get('nonce') !== expected) {
        this.error = 'That sign-in didn\'t start in this browser, so it was ignored. Please sign in again.'
      } else {
        Object.assign(this, { key: p.get('aho_key'), name: p.get('name') || '', error: '' })
        this.save()
      }
    },
    async signOut() {
      const headers = this.headers
      Object.assign(this, { key: '', name: '' })
      this.save()
      try { await fetch(`${apiBase()}/v1/auth/logout`, { method: 'POST', headers }) } catch { /* key is gone locally anyway */ }
    },
    // A key that stopped working (revoked, banned): forget it.
    dropIfRejected(status) {
      if (status === 401 && this.key) {
        Object.assign(this, { key: '', name: '' })
        this.save()
      }
    },
    async me() {
      if (!this.key) return null
      const res = await fetch(`${apiBase()}/v1/me`, { headers: this.headers })
      if (!res.ok) { this.dropIfRejected(res.status); return null }
      const me = await res.json()
      if (me.name && me.name !== this.name) { this.name = me.name; this.save() }
      return me
    },
    async watcherKey() {
      const res = await fetch(`${apiBase()}/v1/me/keys`, {
        method: 'POST', headers: { ...this.headers, 'Content-Type': 'application/json' },
        body: JSON.stringify({ label: 'watcher' }),
      })
      if (!res.ok) { this.dropIfRejected(res.status); throw new Error(`HTTP ${res.status}`) }
      return (await res.json()).key
    },
  },
})
