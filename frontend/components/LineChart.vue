<script setup>
import { computed } from 'vue'
import {
  Chart as ChartJS, LineController, LineElement, PointElement, LinearScale, Tooltip, Filler,
} from 'chart.js'
import { Line } from 'vue-chartjs'
import { dayLabel } from '~/utils/format'

ChartJS.register(LineController, LineElement, PointElement, LinearScale, Tooltip, Filler)

// One series on one y-axis (no dual axes): points = [[epochDay, value], ...].
const props = defineProps({
  points: { type: Array, default: () => [] },
  label: { type: String, default: '' },
  format: { type: Function, default: (v) => String(v) },
  xMin: { type: Number, default: null },
  xMax: { type: Number, default: null },
  height: { type: Number, default: 220 },
})

const data = computed(() => ({
  datasets: [{
    label: props.label,
    data: props.points.map((p) => ({ x: p[0], y: p[1] })),
    borderColor: '#338ced',
    backgroundColor: 'rgba(51, 140, 237, 0.08)',
    fill: 'origin',
    borderWidth: 2,
    pointRadius: 0,
    pointHoverRadius: 5,
    pointHoverBorderWidth: 2,
    pointHoverBorderColor: '#191919',
    spanGaps: true,
    tension: 0,
  }],
}))

const options = computed(() => ({
  responsive: true,
  maintainAspectRatio: false,
  animation: false,
  interaction: { mode: 'nearest', axis: 'x', intersect: false },
  plugins: {
    legend: { display: false },
    tooltip: {
      backgroundColor: '#222222', borderColor: 'rgba(255,255,255,0.1)', borderWidth: 1,
      titleColor: '#efefef', bodyColor: '#efefef', displayColors: false,
      callbacks: {
        title: (items) => dayLabel(items[0].parsed.x),
        label: (ctx) => `${props.label}: ${props.format(ctx.parsed.y)}`,
      },
    },
  },
  scales: {
    x: { type: 'linear', min: props.xMin ?? undefined, max: props.xMax ?? undefined,
         grid: { display: false }, border: { color: '#474747' },
         ticks: { color: '#9c9c9c', maxRotation: 0, maxTicksLimit: 7, callback: (v) => dayLabel(v) } },
    y: { afterFit: (scale) => { scale.width = 64 }, grid: { color: '#303030' }, border: { display: false },
         ticks: { color: '#9c9c9c', maxTicksLimit: 5, callback: (v) => props.format(v) } },
  },
}))
</script>

<template>
  <div :style="{ height: `${height}px` }" class="w-full">
    <Line v-if="points.length > 1" :data="data" :options="options" />
    <p v-else class="text-sm pt-8 text-center" style="color: var(--ink-2)">Not enough data yet.</p>
  </div>
</template>
