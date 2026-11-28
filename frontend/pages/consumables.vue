<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useFactionStore } from '~/stores/faction'
import RecipeTable from '~/components/RecipeTable.vue'

const faction = useFactionStore()
const rows = ref([])
const crafts = ref(1)
const loading = ref(true)
const error = ref('')

async function load() {
  loading.value = true
  error.value = ''
  try {
    const res = await fetch(apiUrl('/consumables', { faction: faction.current, crafts: crafts.value }))
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    rows.value = await res.json()
  } catch (e) {
    error.value = `Couldn't load consumables (${e.message}).`
  } finally {
    loading.value = false
  }
}

const priced = computed(() => rows.value.filter((r) => r.craft_cost != null).length)

onMounted(load)
watch(() => faction.current, load)
let t = null
watch(crafts, () => { clearTimeout(t); t = setTimeout(load, 300) })
</script>

<template>
  <main class="mx-auto max-w-6xl px-4 py-5 space-y-3">
    <div class="flex flex-wrap items-end justify-between gap-3">
      <div>
        <h2 class="text-lg font-semibold">Raid consumables · {{ faction.current }}</h2>
        <p class="text-xs" style="color: var(--ink-2)">
          Craft cost from each reagent's cheapest source vs. what the consumable sells for. Click a row for reagents.
          {{ priced }}/{{ rows.length }} fully priced.
        </p>
      </div>
      <label class="flex items-center gap-2 text-xs" style="color: var(--ink-2)">
        Crafts
        <input v-model.number="crafts" type="number" min="1" max="1000" class="num w-20 rounded px-2 py-1"
               style="background: #000; border: 1px solid var(--hairline); color: var(--ink)" />
      </label>
    </div>
    <p v-if="error" style="color: var(--down)">{{ error }}</p>
    <div class="panel p-2" :style="{ opacity: loading ? 0.5 : 1 }">
      <RecipeTable :rows="rows" show-profession />
    </div>
  </main>
</template>
