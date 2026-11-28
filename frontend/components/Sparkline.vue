<script setup>
import { computed, ref } from 'vue'
import { dayLabel, money } from '~/utils/format'

// points: [[epochDay, value], ...]. A 2px line with a hover readout; no axes.
const props = defineProps({
  points: { type: Array, default: () => [] },
  width: { type: Number, default: 110 },
  height: { type: Number, default: 28 },
  format: { type: Function, default: money },
})

const hover = ref(null)
const pad = 3

const geom = computed(() => {
  const pts = props.points.filter((p) => p && p[1] !== null && p[1] !== undefined)
  if (pts.length < 2) return null
  const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1])
  const x0 = Math.min(...xs), x1 = Math.max(...xs)
  const y0 = Math.min(...ys), y1 = Math.max(...ys)
  const sx = (x) => pad + ((x - x0) / (x1 - x0 || 1)) * (props.width - 2 * pad)
  const sy = (y) => props.height - pad - ((y - y0) / (y1 - y0 || 1)) * (props.height - 2 * pad)
  return { pts: pts.map((p) => ({ x: sx(p[0]), y: sy(p[1]), day: p[0], v: p[1] })) }
})

const path = computed(() => geom.value?.pts.map((p, i) => `${i ? 'L' : 'M'}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' '))

function onMove(e) {
  if (!geom.value) return
  const rect = e.currentTarget.getBoundingClientRect()
  const x = ((e.clientX - rect.left) / rect.width) * props.width
  hover.value = geom.value.pts.reduce((a, b) => (Math.abs(b.x - x) < Math.abs(a.x - x) ? b : a))
}
</script>

<template>
  <span class="relative inline-block align-middle" :style="{ width: `${width}px`, height: `${height}px` }">
    <svg v-if="geom" :width="width" :height="height" :viewBox="`0 0 ${width} ${height}`"
         role="img" :aria-label="`Trend over ${geom.pts.length} days`"
         @mousemove="onMove" @mouseleave="hover = null" style="overflow: visible; cursor: crosshair">
      <path :d="path" fill="none" stroke="var(--series-1)" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" />
      <template v-if="hover">
        <line :x1="hover.x" :x2="hover.x" y1="0" :y2="height" stroke="var(--axis)" stroke-width="1" />
        <circle :cx="hover.x" :cy="hover.y" r="4" fill="var(--series-1)" stroke="var(--panel)" stroke-width="2" />
      </template>
    </svg>
    <span v-else class="text-xs" style="color: var(--ink-2)">—</span>
    <span v-if="hover" class="num absolute z-20 left-1/2 -translate-x-1/2 -top-7 whitespace-nowrap rounded px-1.5 py-0.5 text-[11px]"
          style="background: var(--panel-2); border: 1px solid var(--hairline); color: var(--ink)">
      {{ dayLabel(hover.day) }} · {{ format(hover.v) }}
    </span>
  </span>
</template>
