import { defineStore } from 'pinia'
import { useToolStore } from './tool'
import { useFactionStore } from './faction'

export const useAuctionStore = defineStore('auction', {
  state: () => ({
    items: [],
    total: 0,
    loading: false
  }),
  actions: {
    async fetchAuctions(page = 1, q = '', forceRefresh = false) {
      this.loading = true
      const toolStore = useToolStore()
      const factionStore = useFactionStore()
      const url = apiUrl('/auctions', { page, faction: factionStore.current, q })
      
      try {
        const data = await toolStore.fetchWithCache(url, forceRefresh)
        // The backend returns { items: [...], total: X, ... }
        this.items = data.items || []
        this.total = data.total || 0
      } catch (err) {
        console.error('Failed to fetch auctions:', err)
        this.items = []
      } finally {
        this.loading = false
      }
    }
  }
})