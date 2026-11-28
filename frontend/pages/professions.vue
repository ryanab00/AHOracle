<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useFactionStore } from '~/stores/faction'
import RecipeTable from '~/components/RecipeTable.vue'

const faction = useFactionStore()
const professions = ref(['Alchemy'])
const profession = ref('Alchemy')
const rows = ref([])
const search = ref('')
const minSkill = ref(0)
const profitableOnly = ref(false)
const loading = ref(true)
const error = ref('')

async function load() {
  loading.value = true
  error.value = ''
  try {
    const res = await fetch(apiUrl('/professions', { faction: faction.current, profession: profession.value }))
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    const data = await res.json()
    professions.value = data.professions
    rows.value = data.recipes
  } catch (e) {
    error.value = `Couldn't load recipes (${e.message}).`
  } finally {
    loading.value = false
  }
}

const filtered = computed(() => {
  const q = search.value.trim().toLowerCase()
  return rows.value.filter((r) =>
    (!q || r.output_name.toLowerCase().includes(q) || r.reagents.some((x) => x.name.toLowerCase().includes(q)))
    && r.skill >= (minSkill.value || 0)
    && (!profitableOnly.value || (r.profit != null && r.profit > 0)))
})

onMounted(load)
watch([() => faction.current, profession], load)
</script>

<template>
  <main class="mx-auto max-w-6xl px-4 py-5 space-y-3">
    <div>
      <h2 class="text-lg font-semibold">Professions · {{ faction.current }}</h2>
      <p class="text-xs" style="color: var(--ink-2)">Every recipe that makes an item, priced from this realm's AH. Click a row for reagents.</p>
    </div>

    <div class="flex flex-wrap gap-1" role="tablist" aria-label="Profession">
      <button v-for="p in professions" :key="p" role="tab" :aria-selected="profession === p"
              class="rounded px-2 py-1 text-xs"
              :style="{ background: profession === p ? 'var(--panel-2)' : 'transparent', border: '1px solid var(--hairline)', color: profession === p ? 'var(--ink)' : 'var(--ink-2)' }"
              @click="profession = p">{{ p }}</button>
    </div>

    <div class="flex flex-wrap items-center gap-3 text-xs" style="color: var(--ink-2)">
      <input v-model="search" placeholder="Filter by item or reagent…" aria-label="Filter recipes"
             class="w-56 rounded px-2 py-1" style="background: #000; border: 1px solid var(--hairline); color: var(--ink)" />
      <label class="flex items-center gap-1">Min skill
        <input v-model.number="minSkill" type="number" min="0" max="300" class="num w-16 rounded px-2 py-1"
               style="background: #000; border: 1px solid var(--hairline); color: var(--ink)" />
      </label>
      <label class="flex items-center gap-1"><input v-model="profitableOnly" type="checkbox" /> Profitable only</label>
      <span>{{ filtered.length }} of {{ rows.length }} recipes</span>
    </div>

    <p v-if="error" style="color: var(--down)">{{ error }}</p>
    <div class="panel p-2" :style="{ opacity: loading ? 0.5 : 1 }">
      <RecipeTable :rows="filtered" />
    </div>
  </main>
</template>
