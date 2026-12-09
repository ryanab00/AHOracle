<script setup>
import { computed, ref } from 'vue'

// Copies items as a TSM group import string ("i:2589,i:4306,..."): in TSM,
// open a group's Import/Export tab and paste it to add these items.
const props = defineProps({
  items: { type: Array, default: () => [] },   // item IDs
  label: { type: String, default: 'Copy TSM list' },
})
const ids = computed(() => [...new Set(props.items.filter((i) => Number(i) > 0).map(Number))])
const text = computed(() => ids.value.map((i) => `i:${i}`).join(','))
const state = ref('')   // '', 'copied', 'manual'
const box = ref(null)

async function copy() {
  try {
    await navigator.clipboard.writeText(text.value)
    state.value = 'copied'
    setTimeout(() => { state.value = '' }, 2000)
  } catch {
    // Clipboard blocked: show the text selected so it can be copied by hand.
    state.value = 'manual'
    setTimeout(() => box.value?.select(), 0)
  }
}
</script>

<template>
  <span class="inline-flex items-center gap-1">
    <button class="rounded px-2 py-1 text-xs disabled:opacity-40" :disabled="!ids.length"
            style="border: 1px solid var(--hairline); color: var(--ink-2)"
            :title="`${ids.length} items as a TSM group import string`" @click="copy">
      {{ state === 'copied' ? `Copied ${ids.length} items ✓` : `${label} (${ids.length})` }}
    </button>
    <input v-if="state === 'manual'" ref="box" :value="text" readonly aria-label="TSM import string"
           class="num w-40 rounded px-1 py-0.5 text-xs" style="background: #000; border: 1px solid var(--hairline); color: var(--ink)"
           @blur="state = ''" />
  </span>
</template>
