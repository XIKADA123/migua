<script setup>
const props = defineProps({
  items: { type: Array, default: () => [] },
  // writing：数值还没刻成，标签和刻度轴先摆好，数值/增量/落点留白
  writing: { type: Boolean, default: false },
  axisDelay: { type: Number, default: 0 },
});

const AXES = [
  { x: 215, y: 92 },
  { x: 362, y: 188 },
  { x: 215, y: 315 },
  { x: 68, y: 188 },
];

function goldStyle(item) {
  if (!item.delta) return null;
  if (item.delta > 0) return { left: "50%", width: `${item.delta}%` };
  return { left: `${50 + item.delta}%`, width: `${Math.abs(item.delta)}%` };
}
</script>

<template>
  <svg class="axis" viewBox="0 0 430 400" aria-hidden="true" :style="{ '--axis-delay': `${axisDelay}ms` }">
    <line
      v-for="(axis, index) in AXES"
      :key="index"
      x1="215"
      y1="200"
      :x2="axis.x"
      :y2="axis.y"
      pathLength="1"
    />
  </svg>
  <div
    v-for="item in items"
    :key="item.key"
    class="c"
    :class="[`c-${item.pos}`, { writing }]"
    :style="{ transitionDelay: item.delay || '0ms' }"
  >
    <span class="n">{{ item.label }}</span>
    <span class="row">
      <span class="v" :style="writing ? null : { animationDelay: item.delay }">{{ writing ? "—" : item.value }}</span>
      <span v-if="item.delta && !writing" class="d" :class="item.delta > 0 ? 'up' : 'down'">
        {{ item.delta > 0 ? `+${item.delta}` : `−${Math.abs(item.delta)}` }}
      </span>
    </span>
    <span class="tr">
      <b style="left: 50%"></b>
      <u v-if="item.delta && !writing" :style="goldStyle(item)"></u>
      <i v-if="!writing" :style="{ left: `${item.value}%` }"></i>
    </span>
  </div>
</template>
