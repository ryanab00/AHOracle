<script setup>
import { computed } from 'vue'
import { Chart as ChartJS, BarController, BarElement, LinearScale, Tooltip } from 'chart.js'
import { Bar } from 'vue-chartjs'
import { dayLabel } from '~/utils/format'

ChartJS.register(BarController, BarElement, LinearScale, Tooltip)

// One series of bars anchored at zero: points = [[epochDay, value], ...].
const props = defineProps({
  points: { type: Array, default: () => [] },
  label: { type: String, default: '' },
  xMin: { type: Number, default: null },
  xMax: { type: Number, default: null },
  height: { type: Number, default: 110 },
})

const data = computed(() => ({
  datasets: [{
    label: props.label,
    data: props.points.map((p) => ({ x: p[0], y: p[1] })),
    backgroundColor: '#338ced',
    borderRadius: { topLeft: 4, topRight: 4 },
    borderSkipped: 'bottom',
    barThickness: 6,
  }],
}))

const options = computed(() => ({
  responsive: true,
  maintainAspectRatio: false,
  animation: false,
  plugins: {
    legend: { display: false },
    tooltip: {
      backgroundColor: '#222222', borderColor: 'rgba(255,255,255,0.1)', borderWidth: 1,
      titleColor: '#efefef', bodyColor: '#efefef', displayColors: false,
      callbacks: { title: (items) => dayLabel(items[0].parsed.x) },
    },
  },
  scales: {
    x: { type: 'linear', offset: false, min: props.xMin ?? undefined, max: props.xMax ?? undefined,
         grid: { display: false }, border: { color: '#474747' },
         ticks: { color: '#9c9c9c', maxRotation: 0, maxTicksLimit: 7, callback: (v) => dayLabel(v) } },
    y: { afterFit: (scale) => { scale.width = 64 }, beginAtZero: true, grid: { color: '#303030' }, border: { display: false },
         ticks: { color: '#9c9c9c', maxTicksLimit: 3, precision: 0 } },
  },
}))
</script>

<template>
  <div :style="{ height: `${height}px` }" class="w-full">
    <Bar v-if="points.some(p => p[1])" :data="data" :options="options" />
    <p v-else class="text-xs pt-4 text-center" style="color: var(--ink-2)">No sales detected in this period.</p>
  </div>
</template>
