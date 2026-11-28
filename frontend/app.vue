<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useFactionStore } from '~/stores/faction'
import { useRealmStore } from '~/stores/realm'
import { useToolStore } from '~/stores/tool'

const factionStore = useFactionStore()
const realmStore = useRealmStore()
const toolStore = useToolStore()

const realmValue = computed({
  get: () => realmStore.key,
  set: (v) => {
    const r = realmStore.realms.find((x) => `${x.region}-${x.slug}` === v)
    if (r) realmStore.select(r.region, r.slug)
  },
})

const flavorLabel = { era: 'Era', hardcore: 'Hardcore', sod: 'SoD', anniversary: 'Anniversary', tbc: 'TBC' }

// Now holds an object like { Horde: 16999999, Alliance: 16999998 }
const scanTimes = ref({ Horde: 0, Alliance: 0, Neutral: 0 })

const toggleFaction = () => {
  factionStore.setFaction(factionStore.current === 'Horde' ? 'Alliance' : 'Horde')
}

const factionClass = computed(() => 
  factionStore.current === 'Horde' ? 'faction-horde' : 'faction-alliance'
)

async function loadScanTimes() {
  try {
    const res = await fetch(apiUrl('/last_scan'))
    if (res.ok) scanTimes.value = await res.json()
  } catch (e) {
    console.error("Failed to fetch last scan time")
  }
}

onMounted(async () => {
  await realmStore.load()
  loadScanTimes()
})

watch(() => realmStore.key, loadScanTimes)
</script>

<template>
  <div class="min-h-screen">
    <header class="bg-gray-800 border-b-2 p-4 flex justify-between items-center transition-colors duration-300" :class="factionClass">
      
      <!-- Left: Logo & Nav -->
      <div class="flex items-center space-x-8">
        <h1 class="text-2xl font-bold">AHOracle</h1>
        <nav class="flex space-x-6 text-sm font-medium">
            <NuxtLink to="/" class="text-gray-400 hover:text-white transition">Auction House</NuxtLink>
  <NuxtLink to="/professions" class="text-gray-400 hover:text-white transition">Professions</NuxtLink>
  <NuxtLink to="/consumables" class="text-gray-400 hover:text-white transition">Consumables</NuxtLink>
  <NuxtLink to="/arbitrage" class="text-gray-400 hover:text-white transition">Arbitrage</NuxtLink>
        </nav>
      </div>
      
      <!-- Right Side: Realm, Scan Times & Toggle -->
      <div class="flex items-center space-x-6">

        <!-- Realm selector -->
        <select
          v-if="realmStore.realms.length"
          v-model="realmValue"
          aria-label="Realm"
          class="bg-gray-900 border border-gray-600 rounded-md px-2 py-1 text-sm text-gray-200"
        >
          <option v-for="r in realmStore.realms" :key="`${r.region}-${r.slug}`" :value="`${r.region}-${r.slug}`">
            {{ r.region }} · {{ r.name }}{{ flavorLabel[r.flavor] ? ` (${flavorLabel[r.flavor]})` : '' }}
          </option>
        </select>
        <span v-else-if="realmStore.loaded" class="text-xs text-gray-500">No realms yet</span>

        <!-- Individual Faction Scan Times -->
        <div class="flex flex-col items-end text-xs font-medium space-y-0.5">
          <div class="text-gray-400">
            Horde: <span class="text-red-400">{{ toolStore.formatTimeAgo(scanTimes.Horde) }}</span>
          </div>
          <div class="text-gray-400">
            Alliance: <span class="text-blue-400">{{ toolStore.formatTimeAgo(scanTimes.Alliance) }}</span>
          </div>
        </div>
        
        <!-- Toggle Button -->
        <button 
          @click="toggleFaction"
          class="px-6 py-1.5 rounded-md text-sm font-bold transition-all duration-300 border hover:scale-105"
          :class="factionClass"
        >
          {{ factionStore.current }}
        </button>
      </div>
      
    </header>

    <!-- Keyed on realm so every page reloads its data when the realm changes. -->
    <NuxtPage v-if="realmStore.loaded" :key="realmStore.key" />
  </div>
</template>