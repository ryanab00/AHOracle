import { defineStore } from 'pinia'

const STORAGE_KEY = 'ahoracle.faction'
const FACTIONS = ['Horde', 'Alliance', 'Neutral']

// The faction whose AH every page shows; remembered in this browser.
export const useFactionStore = defineStore('faction', {
  state: () => ({ current: 'Horde' }),
  actions: {
    load() {
      try {
        const saved = localStorage.getItem(STORAGE_KEY)
        if (FACTIONS.includes(saved)) this.current = saved
      } catch {}
    },
    setFaction(faction) {
      if (!FACTIONS.includes(faction)) return
      this.current = faction
      try { localStorage.setItem(STORAGE_KEY, faction) } catch {}
    },
  },
})
