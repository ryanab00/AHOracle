<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useFactionStore } from '~/stores/faction'
import RecipeTable from '~/components/RecipeTable.vue'
import TsmCopy from '~/components/TsmCopy.vue'

const faction = useFactionStore()
const rows = ref([])
const crafts = ref(1)
const scope = ref('raid')
const role = ref('')
const type = ref('')
const maxLevel = ref('')
const SCOPES = [['raid', 'Raid'], ['leveling', 'Leveling'], ['all', 'All']]
const ROLES = [['', 'Any role'], ['tank', 'Tank'], ['melee', 'Melee'], ['caster', 'Caster'], ['healer', 'Healer']]
const TYPES = ['flask', 'potion', 'protection', 'elixir', 'food', 'bandage', 'weapon', 'explosive', 'other']
const loading = ref(true)
const error = ref('')

async function load() {
  loading.value = true
  error.value = ''
  try {
    const res = await fetch(apiUrl('/consumables', {
      faction: faction.current, crafts: crafts.value, scope: scope.value, role: role.value,
      type: type.value, max_level: maxLevel.value,
    }))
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
watch([crafts, maxLevel], () => { clearTimeout(t); t = setTimeout(load, 300) })
watch([scope, role, type], load)
</script>

<template>
  <main class="mx-auto max-w-6xl px-4 py-5 space-y-3">
    <div class="flex flex-wrap items-end justify-between gap-3">
      <div>
        <h2 class="text-lg font-semibold">Consumables · {{ faction.current }}</h2>
        <p class="text-xs" style="color: var(--ink-2)">
          Craft cost from each reagent's cheapest source vs. what the consumable sells for. Click a row for reagents.
          {{ priced }}/{{ rows.length }} fully priced.
        </p>
      </div>
      <div class="flex flex-wrap items-center gap-3 text-xs" style="color: var(--ink-2)">
        <div class="flex gap-1" role="group" aria-label="Scope">
          <button v-for="[k, l] in SCOPES" :key="k" class="rounded px-2 py-1" :aria-pressed="scope === k"
                  :style="{ background: scope === k ? 'var(--panel-2)' : 'transparent', border: '1px solid var(--hairline)', color: scope === k ? 'var(--ink)' : 'var(--ink-2)' }"
                  @click="scope = k">{{ l }}</button>
        </div>
        <select v-model="role" aria-label="Role" class="rounded px-2 py-1" style="background: #000; border: 1px solid var(--hairline); color: var(--ink)">
          <option v-for="[k, l] in ROLES" :key="k" :value="k">{{ l }}</option>
        </select>
        <select v-model="type" aria-label="Type" class="rounded px-2 py-1 capitalize" style="background: #000; border: 1px solid var(--hairline); color: var(--ink)">
          <option value="">Any type</option>
          <option v-for="k in TYPES" :key="k" :value="k">{{ k }}</option>
        </select>
        <label class="flex items-center gap-1">Max level
          <input v-model="maxLevel" type="number" min="1" max="60" placeholder="60" class="num w-14 rounded px-2 py-1"
                 style="background: #000; border: 1px solid var(--hairline); color: var(--ink)" />
        </label>
      <TsmCopy :items="rows.map((r) => r.output_item_id)" />
      <label class="flex items-center gap-2">
        Crafts
        <input v-model.number="crafts" type="number" min="1" max="1000" class="num w-20 rounded px-2 py-1"
               style="background: #000; border: 1px solid var(--hairline); color: var(--ink)" />
      </label>
      </div>
    </div>
    <p v-if="error" style="color: var(--down)">{{ error }}</p>
    <div class="panel p-2" :style="{ opacity: loading ? 0.5 : 1 }">
      <RecipeTable :rows="rows" show-profession show-level />
    </div>
  </main>
</template>
