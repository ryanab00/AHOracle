<script setup>
// Percent change with an arrow and sign, so direction never relies on color alone.
const props = defineProps({ value: { type: Number, default: null }, digits: { type: Number, default: 1 } })
</script>

<template>
  <span v-if="props.value === null || props.value === undefined" class="num" style="color: var(--ink-2)">—</span>
  <span v-else class="num whitespace-nowrap" :style="{ color: props.value > 0 ? 'var(--up)' : props.value < 0 ? 'var(--down)' : 'var(--ink-2)' }">
    {{ props.value > 0 ? '▲' : props.value < 0 ? '▼' : '■' }}
    {{ props.value > 0 ? '+' : '' }}{{ props.value.toFixed(props.digits) }}%
  </span>
</template>
