<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";

import RoundLines from "../components/RoundLines.vue";
import { api } from "../lib/api";
import {
  buildRows,
  cnNum,
  cnRound,
  dateLabel,
  daySentence,
  dayTotals,
  shiftDate,
  sourceMark,
  todayText,
} from "../lib/ledger";
import { useSweep } from "../lib/sweep";
import "../styles/report.css";

const report = ref(null);
const activity = ref(null);
const date = ref("");
const offline = ref(false);
const notFound = ref(false);
const roundOffset = ref(0);
const pageRef = ref(null);
const compact = ref(false);
const tight = ref(false);

// 加载 = 誊写落账（useSweep）：每次取数（含切日期）sweeping=true，数据到达后扫完一趟再落定
const { sweeping, start, finishCycle, onIteration } = useSweep(1200);

let seq = 0;
let resizeObserver = null;

const data = computed(() => buildRows(report.value, activity.value, roundOffset.value));
const totals = computed(() => dayTotals(report.value));
const cumulative = computed(() => Boolean(report.value?.cumulative));
const noData = computed(() => offline.value || notFound.value);
const sentence = computed(() => {
  if (!report.value) return [];
  if (!cumulative.value) return daySentence(report.value);
  // 空日期只看累计：不编当天故事，也不带断轮尾句
  const t = totals.value;
  return [
    { t: "截至这天：" },
    { t: cnNum(t.foraged_entries), g: true },
    { t: "条，" },
    { t: cnNum(t.batch_kept), g: true },
    { t: "条进了批次，累计编成" },
    { t: cnNum(t.compiled_pages), g: true },
    { t: "页。" },
  ];
});
const viewDate = computed(() => report.value?.date || date.value || todayText());
const maxOffset = computed(() => {
  const total = data.value.total || 0;
  return Math.max(0, (Math.ceil(total / 5) - 1) * 5);
});
const canOlder = computed(() => roundOffset.value < maxOffset.value);
const canNewer = computed(() => roundOffset.value > 0);
const wikiPages = computed(() => totals.value.wiki_pages || Number(activity.value?.wiki_pages) || 0);

// 三个大数字不直接跳变：从旧值滚到新值，像账本上补写一笔
const shown = reactive({ foraged_entries: 0, batch_kept: 0, compiled_pages: 0 });
let rollFrame = 0;
// 再慢一点：数字是账上补写，宁可慢，不要像计数器
const ROLL_MS = 3200;

function rollTo(target) {
  if (rollFrame) cancelAnimationFrame(rollFrame);
  const reduce = window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches;
  if (reduce) {
    for (const key of Object.keys(shown)) shown[key] = Number(target[key]) || 0;
    return;
  }
  const from = { ...shown };
  const start = performance.now();
  const step = (now) => {
    const t = Math.min(1, (now - start) / ROLL_MS);
    // 两头都慢的正弦缓动，起手不窜，收尾不急
    const eased = -(Math.cos(Math.PI * t) - 1) / 2;
    for (const key of Object.keys(shown)) {
      const a = Number(from[key]) || 0;
      const b = Number(target[key]) || 0;
      shown[key] = Math.round(a + (b - a) * eased);
    }
    if (t < 1) rollFrame = requestAnimationFrame(step);
  };
  rollFrame = requestAnimationFrame(step);
}

watch(
  totals,
  (value) => {
    if (!noData.value) rollTo(value);
  },
  { immediate: true, deep: true },
);
const rangeText = computed(() => {
  const rows = data.value.rows;
  if (!rows.length) return "";
  const first = rows[0].round;
  const last = rows[rows.length - 1].round;
  return first === last
    ? `第 ${cnRound(first)} 轮`
    : `第 ${cnRound(first)} — ${cnRound(last)} 轮`;
});

async function load() {
  const token = ++seq;
  start();
  offline.value = false;
  notFound.value = false;
  report.value = null;
  activity.value = null;
  roundOffset.value = 0;

  const [reportResult, activityResult] = await Promise.allSettled([
    api.report(date.value),
    api.activity(50),
  ]);
  if (token !== seq) return;

  if (activityResult.status === "fulfilled") activity.value = activityResult.value;
  if (reportResult.status === "fulfilled") {
    report.value = reportResult.value;
  } else {
    const message = reportResult.reason?.message || "";
    if (message.includes("没有日报")) notFound.value = true;
    else offline.value = true;
  }
  finishCycle();
}

function turn(delta) {
  const current = viewDate.value;
  date.value = shiftDate(current, delta);
  load();
}

function older() {
  if (!canOlder.value) return;
  roundOffset.value = Math.min(maxOffset.value, roundOffset.value + 5);
}

function newer() {
  if (!canNewer.value) return;
  roundOffset.value = Math.max(0, roundOffset.value - 5);
}

function onKey(event) {
  const tag = String(event.target?.tagName || "").toLowerCase();
  if (tag === "input" || tag === "textarea") return;
  if (event.key === "ArrowLeft") turn(-1);
  else if (event.key === "ArrowRight") turn(1);
}

onMounted(() => {
  window.addEventListener("keydown", onKey);
  if (pageRef.value) {
    resizeObserver = new ResizeObserver(([entry]) => {
      const box = entry.contentRect;
      compact.value = box.height < 800;
      tight.value = box.height < 700;
    });
    resizeObserver.observe(pageRef.value);
  }
  load();
});

onBeforeUnmount(() => {
  window.removeEventListener("keydown", onKey);
  resizeObserver?.disconnect();
  if (rollFrame) cancelAnimationFrame(rollFrame);
});
</script>

<template>
  <section
    ref="pageRef"
    class="rp-page"
    :class="{ 'is-compact': compact, 'is-tight': tight }"
  >
    <header class="rp-head" :class="{ 'is-offline': offline }">
      <span v-if="offline" class="rp-offline">她不在。</span>
      <div v-if="!noData" class="rp-sum" :class="{ writing: sweeping }">
        <span class="rp-term"><b>{{ noData ? "——" : shown.foraged_entries }}</b></span>
        <span class="rp-arrow">→</span>
        <span class="rp-term"><b>{{ noData ? "——" : shown.batch_kept }}</b></span>
        <span class="rp-arrow">→</span>
        <span class="rp-term result"><b>{{ noData ? "——" : shown.compiled_pages }}</b></span>
      </div>

      <div class="rp-head-meta">
        <span>REPORT / 琥珀</span>
        <span class="rp-date">
          <button class="rp-turn" aria-label="前一天" @click="turn(-1)">‹</button>
          <b>{{ dateLabel(viewDate) }}</b>
          <button class="rp-turn" aria-label="后一天" @click="turn(1)">›</button>
        </span>
      </div>
    </header>

    <div v-if="notFound" class="rp-state">这天她没有出门。</div>

    <div v-else class="rp-body">
      <div class="rp-brief">
        <div v-if="sweeping" class="rp-write-line">
          <span class="rp-write-track">
            <span class="rp-write-head" @animationiteration="onIteration"></span>
          </span>
        </div>
        <p v-else class="rp-say">
          <template v-for="(seg, index) in sentence" :key="index"><em v-if="seg.g">{{ seg.t }}</em><template v-else>{{ seg.t }}</template></template>
        </p>
        <div v-if="!sweeping && !cumulative" class="rp-pager">
          <button type="button" :disabled="!canOlder" @click="older">‹ 更早 5 轮</button>
          <span>{{ rangeText || "还没有轮次" }}</span>
          <button type="button" :disabled="!canNewer" @click="newer">更近 5 轮 ›</button>
        </div>
      </div>

      <div v-if="!cumulative" class="rp-mid">
        <div class="rp-lines">
          <RoundLines :rows="data.rows" :k="data.k" :loading="sweeping" />
        </div>

        <div class="rp-learned">
          <div class="rp-lh">
            <span>她带回来的</span>
            <span v-if="!sweeping && data.learned.length" class="rp-note">今日编成 {{ totals.compiled_pages }} 页 · 下面是其中 {{ data.learned.length }} 条</span>
            <i></i>
          </div>
          <div v-if="sweeping" class="rp-list ph-list">
            <div
              v-for="n in 8"
              :key="'pl' + n"
              class="rp-item ph-item"
              :style="{ '--i': n - 1 }"
            ><i></i><em></em></div>
          </div>
          <template v-else>
            <div v-if="data.learned.length" class="rp-list">
              <div
                v-for="(item, index) in data.learned"
                :key="index"
                class="rp-item"
                :style="{ '--i': index }"
              >
                <b :title="item.title">{{ item.title }}</b>
                <em>{{ sourceMark(item.source) }}</em>
              </div>
            </div>
            <p v-else class="rp-empty">空手</p>
          </template>
        </div>
      </div>

      <footer v-if="!sweeping && !cumulative && data.rows.length" class="rp-foot">
        <span>{{ rangeText }} · 线长＝吃进几条，金段＝留下来的</span>
        <span>知识库 <em>{{ wikiPages }}</em> 页 · 今日 +<em>{{ totals.compiled_pages }}</em></span>
      </footer>
    </div>
  </section>
</template>
