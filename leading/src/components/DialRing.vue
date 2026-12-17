<script setup>
import { computed } from "vue";

import { cnRound, dialTicks } from "../lib/verdict";

const props = defineProps({
  round: { type: Number, default: 0 },
  marks: { type: Array, default: () => [] },
  // writing：加载中只留底圈与中心轴，刻痕还没刻下
  writing: { type: Boolean, default: false },
});

const BASE = 59;
const RT = 33;
const data = computed(() => dialTicks(props.round, props.marks));
const center = computed(() => cnRound(props.round));

function point(angle, radius) {
  const rad = (angle * Math.PI) / 180;
  return {
    x: (BASE + Math.cos(rad) * radius).toFixed(2),
    y: (BASE + Math.sin(rad) * radius).toFixed(2),
  };
}

function tickLine(tick) {
  const inner = point(tick.angle, RT + 4);
  const outer = point(tick.angle, RT + 4 + tick.len);
  return { x1: inner.x, y1: inner.y, x2: outer.x, y2: outer.y };
}

function markLine(mark) {
  const inner = point(mark.angle, RT + 4);
  const outer = point(mark.angle, RT + 20);
  return { x1: inner.x, y1: inner.y, x2: outer.x, y2: outer.y };
}
</script>

<template>
  <svg class="dial" :class="{ writing }" viewBox="0 0 118 118" role="img" :aria-label="`第 ${round} 轮刻环`">
    <circle :cx="BASE" :cy="BASE" :r="RT" class="dial-base" />
    <line
      v-for="(tick, index) in data.ticks"
      :key="`t-${index}`"
      v-bind="tickLine(tick)"
      class="dial-tick"
      :class="{ big: tick.big }"
      :style="{ '--len': tick.len, '--tick-delay': `${tick.delay}ms` }"
    />
    <line
      v-for="(mark, index) in data.marks"
      :key="`m-${index}`"
      v-bind="markLine(mark)"
      class="dial-mark"
      :style="{ '--tick-delay': `${mark.delay}ms` }"
    />
    <text :x="BASE" :y="BASE + 7" text-anchor="middle" class="dial-center">{{ center }}</text>
  </svg>
</template>
