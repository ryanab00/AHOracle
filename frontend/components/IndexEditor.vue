<script setup>
import { ref } from 'vue'

// Edits a basket: { id?, name, items: [{ item_id, name, qty }] }. Emits save / cancel / delete.
const props = defineProps({ initial: { type: Object, required: true } })
const emit = defineEmits(['save', 'cancel', 'delete'])

const name = ref(props.initial.name)
const items = ref(props.initial.items.map((i) => ({ ...i })))
const query = ref('')
const results = ref([])
let timer = null

function search() {
  clearTimeout(timer)
  timer = setTimeout(async () => {
    const q = query.value.trim()
    if (!q) { results.value = []; return }
    const res = await fetch(`${apiBase()}/v1/items/search?q=${encodeURIComponent(q)}&limit=6`)
    results.value = res.ok ? await res.json() : []
  }, 150)
}

function add(r) {
  const existing = items.value.find((i) => i.item_id === r.item_id)
  if (existing) existing.qty += 1
  else items.value.push({ item_id: r.item_id, name: r.item_name, qty: 1 })
  query.value = ''
  results.value = []
}

function save() {
  if (!items.value.length) return
  emit('save', { id: props.initial.id, name: name.value.trim() || 'My index', items: items.value })
}
</script>

<template>
  <div class="panel space-y-3 p-4" style="border-color: var(--accent)">
    <label class="block text-xs" style="color: var(--ink-2)">Index name
      <input v-model="name" maxlength="60" class="mt-1 block w-full max-w-sm rounded px-2 py-1 text-sm"
             style="background: #000; border: 1px solid var(--hairline); color: var(--ink)" />
    </label>

    <div class="relative max-w-sm">
      <input v-model="query" placeholder="Add an item…" aria-label="Add an item to the basket"
             class="w-full rounded px-2 py-1 text-sm" style="background: #000; border: 1px solid var(--hairline)"
             @input="search" @keydown.enter.prevent="results[0] && add(results[0])" />
      <ul v-if="results.length" class="absolute z-30 mt-1 w-full rounded py-1" style="background: var(--panel-2); border: 1px solid var(--hairline)">
        <li v-for="r in results" :key="r.item_id" class="cursor-pointer px-3 py-1 text-sm hover:brightness-150"
            @mousedown.prevent="add(r)">{{ r.item_name }}</li>
      </ul>
    </div>

    <table class="term-table max-w-lg">
      <thead><tr><th>Item</th><th class="r">Quantity</th><th><span class="sr-only">Remove</span></th></tr></thead>
      <tbody>
        <tr v-for="(i, n) in items" :key="i.item_id">
          <td>{{ i.name }}</td>
          <td class="r"><input v-model.number="i.qty" type="number" min="1" max="10000" :aria-label="`Quantity of ${i.name}`"
                               class="num w-20 rounded px-1 text-right" style="background: #000; border: 1px solid var(--hairline); color: var(--ink)" /></td>
          <td class="r"><button class="text-xs" style="color: var(--ink-2)" :aria-label="`Remove ${i.name}`" @click="items.splice(n, 1)">✕</button></td>
        </tr>
        <tr v-if="!items.length"><td colspan="3" style="color: var(--ink-2)">Add items to build the basket.</td></tr>
      </tbody>
    </table>

    <div class="flex gap-2 text-sm">
      <button :disabled="!items.length" class="rounded px-3 py-1 font-bold disabled:opacity-40" style="background: var(--accent); color: #0b0b0b" @click="save">Save index</button>
      <button class="rounded px-3 py-1" style="border: 1px solid var(--hairline)" @click="emit('cancel')">Cancel</button>
      <button v-if="initial.id" class="ml-auto rounded px-3 py-1" style="color: var(--down)" @click="emit('delete', initial.id)">Delete index</button>
    </div>
  </div>
</template>
