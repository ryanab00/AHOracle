import { defineStore } from 'pinia'

// Watchlists live in this browser (localStorage) until accounts exist.
const STORAGE_KEY = 'ahoracle.watchlists'

// First visit: a starter list so the overview isn't empty.
const STARTER = {
  lists: { Main: [13468, 13510, 12360, 13463, 14047, 16204] },
  active: 'Main',
}

export const useWatchlistStore = defineStore('watchlist', {
  state: () => ({ lists: {}, active: 'Main', loaded: false }),
  getters: {
    items: (s) => s.lists[s.active] || [],
    names: (s) => Object.keys(s.lists),
    has: (s) => (id) => (s.lists[s.active] || []).includes(Number(id)),
  },
  actions: {
    load() {
      if (this.loaded) return
      let data = null
      try { data = JSON.parse(localStorage.getItem(STORAGE_KEY) || 'null') } catch {}
      if (!data || typeof data.lists !== 'object') data = structuredClone(STARTER)
      this.lists = data.lists
      this.active = data.lists[data.active] ? data.active : Object.keys(data.lists)[0] || 'Main'
      if (!this.lists[this.active]) this.lists[this.active] = []
      this.loaded = true
    },
    save() {
      try { localStorage.setItem(STORAGE_KEY, JSON.stringify({ lists: this.lists, active: this.active })) } catch {}
    },
    add(id, list = this.active) {
      id = Number(id)
      if (!this.lists[list]) this.lists[list] = []
      if (!this.lists[list].includes(id)) this.lists[list].push(id)
      this.save()
    },
    remove(id, list = this.active) {
      this.lists[list] = (this.lists[list] || []).filter((x) => x !== Number(id))
      this.save()
    },
    toggle(id) { this.has(id) ? this.remove(id) : this.add(id) },
    create(name) {
      name = (name || '').trim()
      if (!name || this.lists[name]) return false
      this.lists[name] = []
      this.active = name
      this.save()
      return true
    },
    deleteList(name) {
      delete this.lists[name]
      if (!Object.keys(this.lists).length) this.lists.Main = []
      if (!this.lists[this.active]) this.active = Object.keys(this.lists)[0]
      this.save()
    },
    setActive(name) {
      if (this.lists[name]) { this.active = name; this.save() }
    },
  },
})
