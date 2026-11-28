import { defineStore } from 'pinia'
import { useToolStore } from './tool'
import { useFactionStore } from './faction'

export const useItemStore = defineStore('item', {
  state: () => ({
    stats: null,
    history: [],
    depth: [],
    listings: [],
    loading: false
  }),
  actions: {
    // /items/{id}/history returns everything the detail page needs in one call:
    // { item, history: [...], depth: { <faction>: [...] }, listings: [...] }
    async fetchItem(itemId, forceRefresh = false) {
      this.loading = true
      const toolStore = useToolStore()
      const faction = useFactionStore().current

      try {
        const data = await toolStore.fetchWithCache(
          `${apiBase()}/items/${itemId}/history`, forceRefresh
        )
        this.stats = { item: data.item }
        this.history = data.history || []
        this.depth = (data.depth && data.depth[faction]) || []
        this.listings = (data.listings || []).filter(l => l.faction === faction)
      } catch (err) {
        console.error('Failed to fetch item:', err)
      } finally {
        this.loading = false
      }
    }
  }
})
