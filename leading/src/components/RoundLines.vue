<script setup>
const props = defineProps({
  rows: { type: Array, default: () => [] },
  k: { type: Number, default: 30 },
  loading: { type: Boolean, default: false },
});

// 线宽 = 条数 * k，k 由 ledger.scaleK 给出：min(30, 720 / 当日最大抓取量)
function lineWidth(row) {
  return `${Math.max(0, row.forage) * props.k}px`;
}

function goldWidth(row) {
  return `${Math.min(row.forage, Math.max(0, row.kept)) * props.k}px`;
}
</script>

<template>
  <div class="rp-linehead">
    <span>轮</span>
    <span></span>
    <span>入库 / 成页</span>
  </div>
  <!-- 誊写中：与正式行同 grid 的占位行，基线 + 金色笔尖逐行扫过 -->
  <template v-if="loading">
    <div
      v-for="i in 5"
      :key="'ph' + i"
      class="rp-line"
      :style="{ '--i': i - 1 }"
    >
      <span class="rp-no hollow"></span>
      <div class="rp-track">
        <div class="rp-rule ph-baseline">
          <span class="rp-write-head"></span>
        </div>
      </div>
      <span class="rp-result hollow"></span>
    </div>
  </template>
  <template v-else-if="rows.length">
    <div
      v-for="(row, index) in rows"
      :key="row.round"
      class="rp-line"
    >
      <span class="rp-no" :class="{ partial: row.partial }">{{ row.round }}</span>
      <div class="rp-track">
        <template v-if="row.forage > 0">
          <div class="rp-rule" :style="{ width: lineWidth(row), '--i': index }">
            <i v-if="row.kept > 0" class="rp-gold" :style="{ width: goldWidth(row) }"></i>
          </div>
          <span class="rp-tail">{{ row.forage }}</span>
        </template>
        <span v-else class="rp-zero">0</span>
      </div>
      <span v-if="row.partial" class="rp-result partial">没编成</span>
      <span v-else-if="row.forage === 0" class="rp-result empty">空手</span>
      <span v-else class="rp-result">{{ row.kept }} 条 · 编 <b>{{ row.compiled }}</b> 页</span>
    </div>
  </template>
  <div v-else class="rp-empty">空手</div>
</template>
