<script setup>
import { computed, onMounted, ref } from "vue";

import PageHead from "../components/PageHead.vue";
import { api } from "../lib/api";
import { useOrbitSweep } from "../lib/sweep";

const PAGE_SIZE = 16;

const payload = ref(null);
const offline = ref(false);
const picked = ref("");
const page = ref(0);
const spin = ref(0);
const anim = ref("idle");
// 首次出现才逐个淡入；换页只放收放动画，两套动画同时跑会打架
const firstReveal = ref(true);
let animTimer = 0;
let wheelAt = 0;

// 加载 = 触角绕轮盘（useOrbitSweep）：绕完最后一圈落在最外圈最新的念头上，内圈节点按角位依次亮起
const { sweeping, revealing, inkOrigin, inkSpan, lit, start, finish, attach } = useOrbitSweep({
  loop: 2400,
  minPass: 760,
});

const TICKS = Array.from({ length: 72 }, (_, index) => {
  const angle = (index / 72) * Math.PI * 2 - Math.PI / 2;
  const long = index % 6 === 0;
  const r1 = long ? 127 : 132;
  const cos = Math.cos(angle);
  const sin = Math.sin(angle);
  return {
    x1: (160 + cos * r1).toFixed(1),
    y1: (160 + sin * r1).toFixed(1),
    x2: (160 + cos * 144).toFixed(1),
    y2: (160 + sin * 144).toFixed(1),
    long,
  };
});

const records = computed(() => payload.value?.records || []);
const pages = computed(() => Math.max(1, Math.ceil(records.value.length / PAGE_SIZE)));
const shown = computed(() =>
  records.value.slice(page.value * PAGE_SIZE, page.value * PAGE_SIZE + PAGE_SIZE)
);
const selected = computed(
  () => shown.value.find((item) => item.ts === picked.value) || shown.value[0] || null
);

// 回答入口已移到对话页：只有她主动问养育人的才答，这里只展示念头和她在找什么
const interests = computed(() => selected.value?.interests || []);

const LINE_MIN = 6;
const useLine = computed(() => shown.value.length > LINE_MIN);

// 一圈十六个节点，角度互不重复；数字统一落在刻线内侧的空白数字环上
const LABEL_R = 110;

const nodes = computed(() => {
  const line = useLine.value;
  const base = [...shown.value].reverse().map((record, index, all) => {
    const t = all.length <= 1 ? 0 : index / (all.length - 1);
    // 角度按节点数均分整圈：首尾各占一格，最后一个不会再绕回正上方和第一个撞在一起
    const slot = index / Math.max(1, all.length);
    const angle = -Math.PI / 2 + slot * Math.PI * 2;
    return {
      record,
      t,
      angle,
      radius: line ? 58 + t * 38 : 82,
      r: 2.5 + Math.min(3.4, (record.interests?.length || 0) * 1.0),
    };
  });
  const placed = base.map((node) => ({
    ...node,
    x: 160 + Math.cos(node.angle) * node.radius,
    y: 160 + Math.sin(node.angle) * node.radius,
  }));
  return placed.map((node, index) => {
    const from = index > 0 ? placed[index - 1] : { x: 160, y: 160 };
    const dx = from.x - node.x;
    const dy = from.y - node.y;
    const len = Math.hypot(dx, dy) || 1;
    const step = Math.min(18, len * 0.6);
    // 数字与轮球同角，固定落在数字环上；引线从球边直达数字，悬停/选中时提亮
    const edge = node.radius + node.r;
    const cos = Math.cos(node.angle);
    const sin = Math.sin(node.angle);
    const tickFrom = Math.min(edge + 2, LABEL_R - 5);
    const tickTo = LABEL_R - 6;
    return {
      record: node.record,
      t: node.t,
      x: node.x,
      y: node.y,
      labelX: 160 + cos * LABEL_R,
      labelY: 160 + sin * LABEL_R + 3,
      tickX1: 160 + cos * tickFrom,
      tickY1: 160 + sin * tickFrom,
      tickX2: 160 + cos * tickTo,
      tickY2: 160 + sin * tickTo,
      r: node.r,
      fx: Number(((dx / len) * step).toFixed(1)),
      fy: Number(((dy / len) * step).toFixed(1)),
    };
  });
});
const spiral = computed(() =>
  nodes.value.map((node, index) => `${index ? "L" : "M"}${node.x.toFixed(1)},${node.y.toFixed(1)}`).join(" ")
);

function pick(record) {
  picked.value = record.ts;
}

function step(delta) {
  if (anim.value !== "idle") return;
  const list = nodes.value.map((node) => node.record.ts);
  if (!list.length) return;
  let index = list.indexOf(selected.value?.ts);
  if (index < 0) index = 0;
  const next = Math.min(list.length - 1, Math.max(0, index + delta));
  picked.value = list[next];
}

function turn(delta) {
  if (anim.value !== "idle") return;
  const next = Math.min(pages.value - 1, Math.max(0, page.value + delta));
  if (next === page.value) return;
  spin.value += delta * 22.5;
  firstReveal.value = false;
  anim.value = "out";
  window.clearTimeout(animTimer);
  animTimer = window.setTimeout(() => {
    page.value = next;
    picked.value = shown.value[0]?.ts || "";
    anim.value = "in";
    animTimer = window.setTimeout(() => {
      anim.value = "idle";
    }, 1560);
  }, 780);
}

// 滚轮按离圆心远近分两区（内圈换选中 / 外圈翻页），都要 preventDefault，别让整页跟着跑
function onWheel(event) {
  const now = Date.now();
  if (now - wheelAt < 160) return;
  wheelAt = now;
  const box = event.currentTarget.getBoundingClientRect();
  const half = Math.min(box.width, box.height) / 2 || 1;
  const dist = Math.hypot(
    event.clientX - (box.left + box.width / 2),
    event.clientY - (box.top + box.height / 2)
  );
  const delta = event.deltaY > 0 ? 1 : -1;
  if (dist / half < 0.62) step(delta);
  else turn(delta);
}

function stamp(ts) {
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return ts || "";
  const p = (n) => String(n).padStart(2, "0");
  return `${p(d.getMonth() + 1)}.${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

// 元素跟触角后面的延迟：(ratio - inkOrigin) * inkSpan，和 useOrbitSweep 给的两个值对齐
function inkDelay(ratio = 0) {
  if (!revealing.value) return 0;
  const origin = inkOrigin.value || 0;
  const span = inkSpan.value || 0;
  return Math.max(0, (ratio - origin) / Math.max(0.001, 1 - origin)) * span;
}

function nodeDelay(index) {
  const count = nodes.value.length;
  const at = count <= 1 ? 0 : index / (count - 1);
  return `${Math.round(inkDelay(at))}ms`;
}

function nodeStyle(node, index) {
  const delay = anim.value === "out" ? (1 - node.t) * 0.03 : index * 0.075;
  return {
    "--d": nodeDelay(index),
    "--sd": `${delay.toFixed(3)}s`,
    "--fx": `${node.fx}px`,
    "--fy": `${node.fy}px`,
  };
}

const spiralStyle = computed(() => ({
  "--from": firstReveal.value ? 1 - inkOrigin.value : 1,
  "--dur": firstReveal.value ? `${inkSpan.value}ms` : "1200ms",
}));

const readDelay = computed(() => `${Math.round(inkDelay(0.6))}ms`);

async function refresh() {
  const keep = picked.value;
  try {
    payload.value = await api.curiosity(0);
    offline.value = false;
    if (page.value > pages.value - 1) page.value = pages.value - 1;
    picked.value = records.value.some((item) => item.ts === keep) ? keep : "";
  } catch (err) {
    offline.value = true;
  } finally {
    finish();
  }
}

onMounted(() => {
  start();
  refresh();
});
</script>

<template>
  <section class="page curio-page" :class="{ 'is-staging': !lit }">
    <PageHead index="08" eyebrow="CURIOSITY / 歧路" title="歧路" desc="只记她真的提出问题的轮次，空轮不落点">
      <template #aside>
        <span class="chip">{{ records.length }} 次抬头</span>
        <button class="btn ghost" @click="refresh">刷新</button>
      </template>
    </PageHead>

    <div v-if="revealing && offline" class="empty-line">她不在。</div>

    <div v-else-if="revealing && !records.length" class="empty-line">还没想过什么。</div>

    <div v-else class="curio-stage" :class="{ 'is-revealing': revealing }">
      <div class="curio-wheel" @wheel.prevent="onWheel">
        <svg
          class="wheel-svg"
          viewBox="0 0 320 320"
          role="img"
          aria-label="念头轮盘，内圈一圈十六个，从正上方顺时针由旧到新"
        >
          <circle v-for="ring in [124, 147]" :key="ring" cx="160" cy="160" :r="ring" class="wheel-ring" />
          <g class="wheel-tick-ring" :style="{ transform: `rotate(${spin}deg)` }">
            <line
              v-for="(tick, index) in TICKS"
              :key="`tick-${index}`"
              :x1="tick.x1"
              :y1="tick.y1"
              :x2="tick.x2"
              :y2="tick.y2"
              class="wheel-tick"
              :class="{ 'is-long': tick.long }"
            />
          </g>

          <template v-if="revealing">
            <g
              v-if="!useLine"
              :key="`orbit-${page}`"
              class="wheel-orbit-wrap"
              :class="{ 'is-out': anim === 'out' }"
            >
              <circle cx="160" cy="160" r="82" class="wheel-orbit" />
            </g>
            <path
              v-if="useLine"
              :key="`spiral-${page}`"
              :d="spiral"
              class="wheel-spiral"
              :class="{ 'is-out': anim === 'out' }"
              pathLength="1"
              :style="spiralStyle"
            />
            <g
              v-for="(node, index) in nodes"
              :key="node.record.ts"
              class="wheel-node"
              :class="{
                active: selected && node.record.ts === selected.ts,
                'is-first': firstReveal,
                'is-out': anim === 'out',
                'is-in': anim === 'in',
              }"
              :style="nodeStyle(node, index)"
              role="button"
              tabindex="0"
              @click="pick(node.record)"
              @keydown.enter="pick(node.record)"
            >
              <line
                :x1="node.tickX1"
                :y1="node.tickY1"
                :x2="node.tickX2"
                :y2="node.tickY2"
                class="node-tick"
              />
              <circle :cx="node.x" :cy="node.y" :r="node.r + 4" class="node-halo" />
              <circle :cx="node.x" :cy="node.y" :r="node.r" class="node-dot" />
              <text :x="node.labelX" :y="node.labelY" text-anchor="middle" class="node-label">{{ node.record.round }}</text>
            </g>
          </template>

          <circle cx="160" cy="160" r="38" class="wheel-core-ring" />

          <g v-if="sweeping" :ref="attach" class="comet-orbit" aria-hidden="true">
            <path d="M126.9 36.4 A128 128 0 0 1 160 32" class="comet-tail" />
            <circle cx="160" cy="32" r="8" class="comet-glow" />
            <circle cx="160" cy="32" r="3.2" class="comet-dot" />
          </g>
        </svg>
        <div class="wheel-core">
          <span class="micro">第</span>
          <b>{{ revealing ? selected?.round ?? "—" : "—" }}</b>
          <span class="micro">轮</span>
          <span v-if="pages > 1" class="wheel-page">{{ page + 1 }} / {{ pages }}</span>
        </div>
      </div>

      <aside class="curio-read" :class="{ 'is-revealed': revealing }" :style="{ '--d': readDelay }">
        <template v-if="!revealing">
          <span class="curio-skel-k"></span>
          <span class="curio-skel-t" style="width: 92%"></span>
          <span class="curio-skel-t" style="width: 64%"></span>
          <span v-for="n in 4" :key="`sl-${n}`" class="curio-skel-line" :style="{ '--w': `${78 - n * 9}%` }"></span>
        </template>
        <template v-else>
          <Transition name="read-swap" mode="out-in">
            <div v-if="selected" :key="selected.ts" class="curio-read-body">
              <div class="curio-read-head">
                <span class="micro">{{ stamp(selected.ts) }}</span>
                <span v-if="selected.fallback" class="badge warn">关键词兜底</span>
              </div>
              <p class="curio-read-thought">{{ selected.thought || "没有留下念头。" }}</p>
              <ul class="curio-asks" v-if="interests.length">
                <li v-for="(item, idx) in interests" :key="`${item.query}-${idx}`">
                  <span class="ask-q">{{ item.query }}</span>
                  <span class="ask-topic">{{ item.topic }}</span>
                  <span class="ask-why">{{ item.why }}</span>
                </li>
              </ul>
              <p v-else class="curio-none">这一轮没有想追的新问题。</p>
              <p class="curio-hint">内圈滚动换念头，外圈滚动换一批</p>
            </div>
          </Transition>
        </template>
      </aside>
    </div>
  </section>
</template>
