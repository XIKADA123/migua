<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from "vue";

import { TRACE_BASE, clockStamp } from "../lib/trace";

const props = defineProps({
  peaks: { type: Array, default: () => [] },
  width: { type: Number, default: 1280 },
  t0: { type: Number, default: 0 },
  t1: { type: Number, default: 0 },
  rangeMin: { type: Number, default: 0 },
  rangeMax: { type: Number, default: 0 },
  selectedId: { type: String, default: "" },
  now: { type: Number, default: () => Date.now() },
  awaiting: { type: Boolean, default: false },
  typing: { type: Boolean, default: false },
  forming: { type: Boolean, default: false },
  revealing: { type: Boolean, default: false },
  revealOrigin: { type: Number, default: 0 },
  revealSpan: { type: Number, default: 0 },
});

const emit = defineEmits(["select", "clear", "view"]);

const buttons = {};
const dragging = ref(false);

const right = computed(() => Math.max(42, props.width - 42));

const ticks = computed(() => {
  const list = [];
  let index = 0;
  for (let x = 42; x <= right.value; x += 24) {
    list.push({ x, long: index % 10 === 0 });
    index += 1;
  }
  return list;
});

const nowLabel = computed(() => (props.awaiting ? "她在想" : "正在说"));

function peakBox(peak) {
  if (peak.level === 0) {
    const width = peak.hit || 24;
    return {
      left: `${peak.x - width / 2}px`,
      top: `${TRACE_BASE - 14}px`,
      width: `${width}px`,
      height: "28px",
    };
  }
  // 热区只罩住山尖，峰挤时跟着收窄，绝不互相盖住
  const width = peak.hit || 24;
  return {
    left: `${peak.x - width / 2}px`,
    top: `${peak.y - 10}px`,
    width: `${width}px`,
    height: `${TRACE_BASE - peak.y + 18}px`,
  };
}

const LEVEL_NAME = ["", "D1", "D2", "D3"];

// 峰跟在扫头后面升起：横坐标越靠右延迟越晚，延迟 = (ratio - revealOrigin) * revealSpan
function peakDelay(peak) {
  if (!props.revealing || !props.revealSpan) return 0;
  const ratio = (peak.x - 42) / Math.max(1, props.width - 84);
  return Math.max(0, ratio - props.revealOrigin) * props.revealSpan;
}

function peakLabel(peak) {
  if (peak.level === 0) return `暗点，这一段有 ${peak.sentences} 句`;
  const state = peak.level === 3 ? "永久留痕" : peak.state === "bright" ? "还亮着" : "已经暗了";
  return `${LEVEL_NAME[peak.level]}，${state}，${peak.sentences} 句`;
}

function setButton(id, element) {
  if (element) buttons[id] = element;
  else delete buttons[id];
}

// ---------- 滚轮放大 / 按住拖动 ----------
let drag = null;
let suppressClick = false;

function plotWidth() {
  return Math.max(1, props.width - 84);
}

function spanMs() {
  return Math.max(1, props.t1 - props.t0);
}

function clampView(start, span) {
  const min = props.rangeMin;
  const max = props.rangeMax;
  const full = Math.max(60000, max - min);
  const width = Math.min(full, Math.max(3 * 60000, span));
  let from = Math.max(min, Math.min(start, max - width));
  return { start: from, end: from + width, full: width >= full - 1000 };
}

function onWheel(event) {
  if (!(props.t1 > props.t0) || !(props.rangeMax > props.rangeMin)) return;
  event.preventDefault();

  const rect = event.currentTarget?.getBoundingClientRect?.();
  if (!rect) return;
  const x = Math.max(42, Math.min(right.value, event.clientX - rect.left));
  const ratio = (x - 42) / plotWidth();
  const at = props.t0 + ratio * spanMs();

  const factor = event.deltaY > 0 ? 1.25 : 0.8;
  const nextSpan = spanMs() * factor;
  const view = clampView(at - ratio * nextSpan, nextSpan);
  emit("view", view.full ? null : { start: view.start, end: view.end });
}

function onDown(event) {
  if (event.button !== 0) return;
  if (event.target?.closest?.(".trace-peak")) return;
  if (!(props.t1 > props.t0)) return;
  drag = { x: event.clientX, t0: props.t0, t1: props.t1, moved: false };
  dragging.value = true;
  event.currentTarget.setPointerCapture?.(event.pointerId);
}

function onMove(event) {
  if (!drag) return;
  const dx = event.clientX - drag.x;
  if (Math.abs(dx) > 3) drag.moved = true;
  if (!drag.moved) return;

  const span = drag.t1 - drag.t0;
  const shift = -(dx / plotWidth()) * span;
  const view = clampView(drag.t0 + shift, span);
  emit("view", view.full ? null : { start: view.start, end: view.end });
}

function onUp() {
  if (!drag) return;
  if (drag.moved) {
    suppressClick = true;
    setTimeout(() => {
      suppressClick = false;
    }, 160);
  }
  drag = null;
  dragging.value = false;
}

function onPeak(id) {
  if (suppressClick) return;
  emit("select", id);
}

function onClearClick(event) {
  if (suppressClick) return;
  const rect = event?.currentTarget?.getBoundingClientRect?.();
  if (!rect || !props.peaks.length) {
    emit("clear");
    return;
  }
  // 峰挤在一起时按钮很窄，缝隙里的点击按「最近峰」判定，避免点空或点错
  const x = event.clientX - rect.left;
  let best = null;
  for (const peak of props.peaks) {
    const dx = Math.abs(peak.x - x);
    if (dx <= 14 && (!best || dx < best.dx)) best = { id: peak.id, dx };
  }
  if (best) {
    emit("select", best.id);
    return;
  }
  emit("clear");
}

function onKeydown(event) {
  if (event.key === "Escape") {
    emit("clear");
    return;
  }
  if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
  const tag = String(event.target?.tagName || "").toLowerCase();
  if (tag === "input" || tag === "textarea") return;
  if (!props.peaks.length) return;
  event.preventDefault();
  const current = props.peaks.findIndex((peak) => peak.id === props.selectedId);
  const index = current < 0 ? props.peaks.length - 1 : current;
  const nextIndex = event.key === "ArrowLeft"
    ? Math.max(0, index - 1)
    : Math.min(props.peaks.length - 1, index + 1);
  const next = props.peaks[nextIndex];
  emit("select", next.id);
  nextTick(() => buttons[next.id]?.focus());
}

onMounted(() => {
  window.addEventListener("keydown", onKeydown);
});

onBeforeUnmount(() => {
  window.removeEventListener("keydown", onKeydown);
});
</script>

<template>
  <div
    class="trace-line"
    :class="{ 'is-dragging': dragging, 'is-forming': forming, 'is-inking': revealing }"
    @wheel="onWheel"
    @pointerdown="onDown"
    @pointermove="onMove"
    @pointerup="onUp"
    @pointercancel="onUp"
    @dblclick="emit('view', null)"
  >
    <svg
      class="trace-svg"
      :width="width"
      :height="270"
      :viewBox="`0 0 ${width} 270`"
      aria-hidden="true"
    >
      <rect
        class="trace-clear"
        x="0"
        y="0"
        :width="width"
        height="270"
        @click="onClearClick"
      />

      <line class="trace-base" x1="42" :x2="right" :y1="TRACE_BASE" :y2="TRACE_BASE" />

      <line
        v-for="tick in ticks"
        :key="tick.x"
        class="trace-tick"
        :class="{ long: tick.long }"
        :x1="tick.x"
        :x2="tick.x"
        y1="214"
        :y2="tick.long ? 222 : 218"
      />

      <g
        v-for="peak in peaks"
        :key="peak.id"
        class="trace-peak-group"
        :style="{ '--d': `${peakDelay(peak)}ms` }"
      >
        <g :key="`${peak.id}-${peak.level}`" class="trace-peak-shape">
          <template v-if="peak.level === 0">
            <circle
              class="trace-dot"
              :class="{ active: selectedId === peak.id }"
              :cx="peak.x"
              :cy="TRACE_BASE"
              :r="selectedId === peak.id ? 3.6 : 2.4"
            />
          </template>
          <template v-else>
            <line
              class="trace-drop"
              :class="`is-${peak.state}`"
              :x1="peak.x"
              :x2="peak.x"
              :y1="peak.y"
              :y2="TRACE_BASE"
            />
            <path class="trace-peak-path" :class="`is-${peak.state}`" :d="peak.path" />
            <circle
              v-if="peak.level === 3"
              class="trace-crown"
              :cx="peak.x"
              :cy="peak.y"
              r="5.6"
            />
          </template>
        </g>
        <circle
          v-if="selectedId === peak.id"
          class="trace-apex-ring"
          :cx="peak.x"
          :cy="peak.level === 0 ? TRACE_BASE : peak.y"
          r="4.4"
        />
        <circle
          class="trace-apex"
          :class="[`is-${peak.state}`, { active: selectedId === peak.id }]"
          :cx="peak.x"
          :cy="peak.level === 0 ? TRACE_BASE : peak.y"
          :r="selectedId === peak.id ? 3.4 : 2.4"
        />
      </g>

      <circle class="trace-now-core" :cx="right" :cy="TRACE_BASE" r="3.2" />
      <circle
        class="trace-now-ring"
        :class="{ breathe: awaiting }"
        :cx="right"
        :cy="TRACE_BASE"
        :r="typing ? 11 : 9"
      />
    </svg>

    <template v-for="peak in peaks" :key="`when-${peak.id}`">
      <span
        v-if="peak.labelRow >= 0"
        class="trace-when"
        :class="{ 'is-dot': peak.level === 0 }"
        :style="{ left: `${peak.x}px`, top: `${218 + peak.labelRow * 18}px` }"
      >{{ peak.caption }}</span>
    </template>

    <span class="trace-now" :class="{ thinking: awaiting }">
      <b>{{ nowLabel }}</b>
      <em>{{ clockStamp(now) }}</em>
    </span>

    <button
      v-for="peak in peaks"
      :key="`btn-${peak.id}`"
      :ref="(element) => setButton(peak.id, element)"
      class="trace-peak"
      :style="peakBox(peak)"
      :aria-label="peakLabel(peak)"
      @click="onPeak(peak.id)"
    ></button>
  </div>
</template>
