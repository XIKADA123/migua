<script setup>
import { shortTime, stepLabel } from "../lib/format";

defineProps({
  steps: { type: Array, default: () => [] },
  compact: { type: Boolean, default: false },
});

function span(step) {
  if (!step.started_ts) return "";
  const start = new Date(step.started_ts).getTime();
  const end = step.finished_ts ? new Date(step.finished_ts).getTime() : Date.now();
  if (!Number.isFinite(start) || !Number.isFinite(end)) return "";
  const seconds = Math.max(0, (end - start) / 1000);
  return seconds < 60 ? `${seconds.toFixed(seconds < 10 ? 1 : 0)}s` : `${Math.floor(seconds / 60)}m${Math.round(seconds % 60)}s`;
}

function mark(step) {
  if (step.status === "running") return "进行中";
  if (step.status === "failed") return "中断";
  return "完成";
}
</script>

<template>
  <ol class="round-steps" :class="{ compact }">
    <li v-for="(step, index) in steps" :key="`${index}-${step.name}`" :class="step.status">
      <span class="step-dot"></span>
      <div class="step-main">
        <div class="step-line">
          <b>{{ stepLabel(step.name) }}</b>
          <span class="step-time">{{ shortTime(step.started_ts) }}</span>
          <span v-if="span(step)" class="step-dur">{{ span(step) }}</span>
        </div>
        <p>{{ step.detail || "等待执行" }}</p>
      </div>
      <span class="step-mark">{{ mark(step) }}</span>
    </li>
    <li v-if="!steps.length" class="empty-step">还没有步骤记录。</li>
  </ol>
</template>
