import { defineStore } from 'pinia'

// User-defined basket indices, saved in this browser.
// Each: { id, name, items: [{ item_id, name, qty }] }
const STORAGE_KEY = 'ahoracle.customIndices'

export const useCustomIndicesStore = defineStore('customIndices', {
  state: () => ({ list: [], loaded: false }),
  actions: {
    load() {
      if (this.loaded) return
      try { this.list = JSON.parse(localStorage.getItem(STORAGE_KEY) || '[]') } catch { this.list = [] }
      this.loaded = true
    },
    save() {
      try { localStorage.setItem(STORAGE_KEY, JSON.stringify(this.list)) } catch {}
    },
    upsert(index) {
      const clean = {
        id: index.id || `c${Date.now().toString(36)}`,
        name: (index.name || 'My index').slice(0, 60),
        items: index.items.filter((i) => i.qty > 0).slice(0, 40)
          .map((i) => ({ item_id: Number(i.item_id), name: i.name, qty: Math.min(10000, Math.max(1, Math.round(i.qty))) })),
      }
      const at = this.list.findIndex((x) => x.id === clean.id)
      if (at >= 0) this.list[at] = clean
      else this.list.push(clean)
      this.save()
      return clean
    },
    remove(id) {
      this.list = this.list.filter((x) => x.id !== id)
      this.save()
    },
  },
})

// "13510:1,13446:4" for /v1/market/index
export const basketParam = (index) => index.items.map((i) => `${i.item_id}:${i.qty}`).join(',')
