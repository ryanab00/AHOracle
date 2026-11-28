import { defineStore } from 'pinia'

const STORAGE_KEY = 'ahoracle.realm'

function readSaved() {
  try {
    return JSON.parse(localStorage.getItem(STORAGE_KEY) || 'null')
  } catch {
    return null
  }
}

export const useRealmStore = defineStore('realm', {
  state: () => ({
    realms: [],      // from GET /realms, most recently scanned first
    current: null,   // { region, slug }; null = let the API pick the latest realm
    loaded: false,
  }),
  getters: {
    key: (s) => (s.current ? `${s.current.region}-${s.current.slug}` : 'default'),
    active: (s) =>
      s.realms.find((r) => s.current && r.region === s.current.region && r.slug === s.current.slug)
      || s.realms[0] || null,
  },
  actions: {
    async load() {
      try {
        const res = await fetch(`${apiBase()}/realms`)
        this.realms = res.ok ? await res.json() : []
      } catch (e) {
        console.error('Failed to load realms', e)
        this.realms = []
      }
      const saved = readSaved()
      const valid = saved && this.realms.some((r) => r.region === saved.region && r.slug === saved.slug)
      this.current = valid ? saved
        : this.realms[0] ? { region: this.realms[0].region, slug: this.realms[0].slug } : null
      this.loaded = true
    },
    select(region, slug) {
      this.current = { region, slug }
      try { localStorage.setItem(STORAGE_KEY, JSON.stringify(this.current)) } catch {}
    },
  },
})
