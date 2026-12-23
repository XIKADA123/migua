<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from "vue";

import DialRing from "../components/DialRing.vue";
import TraitCompass from "../components/TraitCompass.vue";
import { api } from "../lib/api";
import { useInkSweep } from "../lib/sweep";
import { bodyBias, displayOffset } from "../lib/traitOffset";
import { cnRound, verdictLines, traceTo } from "../lib/verdict";
import "../styles/growth.css";

const payload = ref(null);
const events = ref([]);
const messages = ref([]);
const offline = ref(false);
const scale = ref(1);

const dividerRef = ref(null);

// 加载即刻针书写（useInkSweep）：刻线自上而下滑，数据到达后补完最后一趟停在里程碑横线上
const { sweeping, revealing, inkOrigin, inkSpan, lit, start, finish, attach } = useInkSweep({
  loop: 2200,
  minPass: 900,
  axis: "y",
  distance: () => {
    const el = dividerRef.value;
    if (!el) return 0;
    // 停在里程碑标题那根横线的中线上（-76 是刻线自身高度的一半）
    return Math.max(160, el.offsetTop + el.offsetHeight / 2 - 76);
  },
});
let hasLoaded = false;

// 按「刻线走到哪」给每个元素浮现延迟：(ratio - inkOrigin) * inkSpan，跟 useInkSweep 对齐
function inkDelay(ratio = 0) {
  if (!revealing.value) return 0;
  const origin = inkOrigin.value || 0;
  const span = inkSpan.value || 0;
  return Math.max(0, (ratio - origin) / Math.max(0.001, 1 - origin)) * span;
}

const sayGhost = ["94%", "82%", "97%", "68%"];

let timer = 0;
let traceKey = "";

const TRAITS = [
  { key: "curiosity", label: "好奇", pos: "t", at: 0.12 },
  { key: "caution", label: "审慎", pos: "b", at: 0.5 },
  { key: "openness", label: "开放", pos: "l", at: 0.34 },
  { key: "stubbornness", label: "固执", pos: "r", at: 0.38 },
];

const roundNo = computed(() => Math.max(0, Math.round(Number(payload.value?.state?.round) || 0)));
const reached = computed(() => {
  const list = payload.value?.milestones?.reached;
  return Array.isArray(list) ? list : [];
});
const lines = computed(() => (payload.value ? verdictLines(payload.value.state || {}, reached.value) : []));
// 三围只修四角的显示（traitOffset.bodyBias）；判读句用真值，这里算一次给四个角共用
const bias = computed(() => bodyBias(payload.value?.state?.status || {}));
const traits = computed(() => {
  const personality = payload.value?.state?.personality || {};
  return TRAITS.map((item) => {
    const value = Math.min(100, Math.max(0, Math.round(Number(personality[item.key]) || 0)));
    return {
      ...item,
      value,
      delta: Math.round(displayOffset(value, bias.value)),
      delay: `${Math.round(inkDelay(item.at))}ms`,
    };
  });
});

function lineDelay(index) {
  return `${Math.round(inkDelay(0.18 + index * 0.12))}ms`;
}

const dialDelay = computed(() => `${Math.round(inkDelay(0.3))}ms`);
const axisDelay = computed(() => Math.round(inkDelay(0.3)));

function mileDelay(index) {
  return `${Math.round(inkDelay(0.94) + index * 100)}ms`;
}
const restDelay = computed(() => `${Math.round(inkDelay(0.98) + 260)}ms`);

function stamp(value) {
  const date = new Date(String(value));
  if (Number.isNaN(date.getTime())) return "—";
  const pad = (n) => String(n).padStart(2, "0");
  return `${pad(date.getMonth() + 1)}/${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function sourceOf(milestone) {
  const trace = traceTo(milestone, events.value, messages.value);
  if (!trace) return null;
  const at = stamp(trace.at);
  if (trace.quote) {
    return [
      { t: "从 " },
      { t: at, g: true },
      { t: " 那次对话里长出来的：你说「" },
      { t: trace.quote },
      { t: "」，" },
      { t: trace.action },
      { t: "。" },
    ];
  }
  return [
    { t: at, g: true },
    { t: "，" },
    { t: trace.action },
    { t: "，她就过了那道线。" },
  ];
}

const milestones = computed(() =>
  reached.value
    .filter((item) => item && typeof item === "object")
    .slice()
    .sort((a, b) => (Number(b.round) || 0) - (Number(a.round) || 0))
    .slice(0, 3)
    .map((item) => ({
      name: item.name,
      round: item.round,
      timeText: stamp(item.ts),
      source: sourceOf(item),
    })),
);
const restCount = computed(() => Math.max(0, reached.value.length - 3));

function focusMilestone(item) {
  if (!item) return;
  localStorage.setItem(
    "miluan_chat_focus",
    JSON.stringify({ ts: reached.value.find((row) => row?.round === item.round)?.ts || "", round: item.round }),
  );
  location.hash = "#/chat";
}

function updateScale() {
  const width = window.innerWidth;
  scale.value = width >= 1240 ? 1 : Math.max(0.78, (width - 84) / 1190);
}

async function loadTraces() {
  try {
    const [eventData, historyData] = await Promise.all([
      api.events(200),
      api.chatHistory(200),
    ]);
    events.value = Array.isArray(eventData?.events) ? eventData.events : [];
    messages.value = Array.isArray(historyData?.messages) ? historyData.messages : [];
  } catch (error) {
    events.value = [];
    messages.value = [];
  }
}

async function refresh(initial = false) {
  const first = initial && !hasLoaded;
  if (first) start();
  try {
    const stateData = await api.state();
    payload.value = stateData;
    offline.value = false;
    const key = (stateData?.milestones?.reached || [])
      .map((item) => `${item?.round}:${item?.ts}`)
      .join("|");
    if (initial || key !== traceKey) {
      traceKey = key;
      await loadTraces();
    }
  } catch (error) {
    if (!payload.value) offline.value = true;
  } finally {
    if (first) {
      hasLoaded = true;
      finish();
    }
  }
}

onMounted(async () => {
  updateScale();
  window.addEventListener("resize", updateScale);
  await refresh(true);
  timer = setInterval(() => refresh(false), 6000);
});

onBeforeUnmount(() => {
  window.removeEventListener("resize", updateScale);
  clearInterval(timer);
});
</script>

<template>
  <section class="grow" :class="{ 'is-writing': !revealing, 'is-staging': !lit }" :style="{ transform: `translateX(-50%) scale(${scale})` }">
    <header class="grow-head">
      <span v-if="offline" class="grow-offline">她不在。</span>
      <span>第 <b>{{ payload ? cnRound(roundNo) : "—" }}</b> 轮</span>
      <i>·</i>
      <span class="gh-ticks"><b>{{ payload ? cnRound(roundNo) : "—" }}</b> 道刻</span>
    </header>

    <div v-if="!offline" class="grow-body">
      <div class="stage">
        <div class="say">
          <template v-if="!revealing">
            <p
              v-for="(w, i) in sayGhost"
              :key="`skel-${i}`"
              class="say-skel-line"
              :style="{ '--w': w }"
            ><i></i></p>
          </template>
          <template v-else>
            <p
              v-for="(line, index) in lines"
              :key="`line-${index}`"
              class="say-line"
              :style="{ '--i': index, '--d': lineDelay(index) }"
            >
              <s class="mark"></s><template v-for="(seg, segIndex) in line" :key="segIndex"><em v-if="seg.g">{{ seg.t }}</em><template v-else>{{ seg.t }}</template></template>
            </p>
          </template>
        </div>

        <div class="side">
          <TraitCompass :items="traits" :writing="!revealing" :axis-delay="axisDelay" />
          <DialRing
            :round="roundNo"
            :marks="reached"
            :writing="!revealing"
            :key="revealing ? `dial-${roundNo}-${reached.length}` : 'dial-loading'"
            :style="{ '--dial-delay': dialDelay }"
          />
          <span v-if="revealing && roundNo > 72" class="dial-note">每刻五轮</span>
        </div>
      </div>

      <div class="mile">
        <div ref="dividerRef" class="hd">
          <span>里程碑 · {{ payload ? cnRound(reached.length) : "—" }}</span>
          <i></i>
          <span v-if="!revealing || !payload">正在刻下</span>
          <span v-else>{{ reached.length ? "每跨过一次，年轮上留一道刻" : "她还没跨过第一道" }}</span>
        </div>
        <template v-if="!revealing || !payload">
          <div v-for="n in 2" :key="`mskel-${n}`" class="mile-skel">
            <span class="mile-skel-ln"></span>
            <span class="mile-skel-nm"></span>
          </div>
        </template>
        <template v-else>
          <div
            v-for="(item, index) in milestones"
            :key="`mile-${index}`"
            class="it"
            :style="{ '--d': mileDelay(index) }"
            role="button"
            tabindex="0"
            @click="focusMilestone(item)"
            @keydown.enter.prevent="focusMilestone(item)"
            @keydown.space.prevent="focusMilestone(item)"
          >
            <span class="ln"></span>
            <div class="nm">
              <b>{{ item.name }}</b>
              <span>第 {{ cnRound(item.round) }} 轮 · {{ item.timeText }}</span>
            </div>
            <p v-if="item.source" class="src">
              <template v-for="(seg, segIndex) in item.source" :key="segIndex"><em v-if="seg.g">{{ seg.t }}</em><template v-else>{{ seg.t }}</template></template>
            </p>
          </div>
          <div v-if="restCount" class="mile-rest" :style="{ '--d': restDelay }">还有 {{ cnRound(restCount) }} 次没有列出来</div>
        </template>
      </div>
    </div>

    <span
      v-if="sweeping"
      :ref="attach"
      class="grow-scan-line"
      aria-hidden="true"
    ></span>
  </section>
</template>
