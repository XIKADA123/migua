<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";

import PageHead from "../components/PageHead.vue";
import { api } from "../lib/api";
import { shortStamp } from "../lib/format";
import { useGrowSweep } from "../lib/sweep";

const payload = ref(null);
const offline = ref(false);
const selectedSlug = ref("");
const query = ref("");
const listRef = ref(null);
const readRef = ref(null);

// 加载用 useGrowSweep：等待时慢循环，内容就绪后提速收笔，sweeping 落定后内容才出场
const { sweeping, start, finish, attachLine, attachTip } = useGrowSweep({ loop: 2600, passMs: 700 });

const pages = computed(() => {
  const list = [...(payload.value?.pages || [])];
  return list.sort((a, b) =>
    String(b.meta?.last_updated || "").localeCompare(String(a.meta?.last_updated || ""))
  );
});

// 检索权重：标题 > slug > 关键词 > 正文，多个词按 AND 处理
const filtered = computed(() => {
  const terms = query.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (!terms.length) return pages.value;
  const scored = [];
  for (const page of pages.value) {
    const title = titleOf(page).toLowerCase();
    const slug = page.slug.toLowerCase();
    const keywordsLower = keywords(page).map((item) => String(item).toLowerCase());
    const body = bodyOf(page).toLowerCase();
    let score = 0;
    let all = true;
    for (const term of terms) {
      let hit = 0;
      if (title.includes(term)) hit += 6;
      if (slug.includes(term)) hit += 4;
      if (keywordsLower.some((keyword) => keyword.includes(term))) hit += 3;
      if (body.includes(term)) hit += 1;
      if (!hit) {
        all = false;
        break;
      }
      score += hit;
    }
    if (all) scored.push({ page, score });
  }
  scored.sort((a, b) => b.score - a.score);
  return scored.map((item) => item.page);
});

const selected = computed(() => {
  const list = filtered.value;
  if (!list.length) return null;
  return list.find((page) => page.slug === selectedSlug.value) || list[0];
});

function titleOf(page) {
  const line = String(page.body || "").split("\n").find((item) => item.startsWith("# "));
  return line ? line.slice(2).trim() : page.slug;
}

function bodyOf(page) {
  const lines = String(page.body || "").split("\n");
  const index = lines.findIndex((line) => line.startsWith("# "));
  if (index >= 0) lines.splice(index, 1);
  return lines.join("\n").trim();
}

function keywords(page) {
  const list = page.meta?.search_keywords || [];
  return Array.isArray(list) ? list : [];
}

function links(page) {
  const list = page.meta?.source_links || [];
  return Array.isArray(list) ? list : [];
}

// 养育人说的话编成了页：来源写成 keeper://answer/<id>，改口按钮靠这个 id 反查
const KEEPER_PREFIX = "keeper://answer/";
function keeperId(link) {
  const text = String(link || "");
  return text.startsWith(KEEPER_PREFIX) ? text.slice(KEEPER_PREFIX.length) : "";
}
const keeperLinks = computed(() => links(selected.value || {}).filter((link) => keeperId(link)));
const sourceLinks = computed(() => links(selected.value || {}).filter((link) => !keeperId(link)));

const fixId = ref("");
const fixText = ref("");
const fixBusy = ref(false);
const fixMsg = ref("");

function openFix(link) {
  fixId.value = keeperId(link);
  fixText.value = "";
  fixMsg.value = "";
}
function closeFix() {
  fixId.value = "";
  fixText.value = "";
}
async function submitFix(link) {
  const id = keeperId(link);
  const text = fixText.value.trim();
  if (!id || !text || fixBusy.value) return;
  fixBusy.value = true;
  fixMsg.value = "";
  try {
    await api.reviseAnswer(id, text);
    closeFix();
    fixMsg.value = "改口递进去了，等她判。";
  } catch (err) {
    fixMsg.value = `没递进去：${err.message || err}`;
  } finally {
    fixBusy.value = false;
  }
}

function confidence(page) {
  const value = Number(page.meta?.confidence);
  return Number.isFinite(value) ? value.toFixed(2) : "—";
}

function confidenceClass(page) {
  const value = Number(page.meta?.confidence);
  if (!Number.isFinite(value)) return "";
  if (value >= 0.7) return "ok";
  if (value >= 0.5) return "warn";
  return "bad";
}

function pick(page) {
  selectedSlug.value = page.slug;
}

function move(step) {
  const list = filtered.value;
  if (!list.length) return;
  const current = list.findIndex((page) => page.slug === selected.value?.slug);
  const next = list[(current + step + list.length) % list.length];
  selectedSlug.value = next.slug;
  nextTick(() => {
    listRef.value?.querySelector(".wiki-card.active")?.scrollIntoView({ block: "nearest" });
  });
}

function escapeReg(text) {
  return String(text).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

// 切成命中/未命中片段交给模板用 <mark> 渲染，禁止 v-html
function highlight(text) {
  const value = String(text ?? "");
  const terms = query.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (!terms.length) return [{ text: value, hit: false }];
  const pattern = [...terms].sort((a, b) => b.length - a.length).map(escapeReg).join("|");
  const parts = value.split(new RegExp(`(${pattern})`, "gi"));
  return parts
    .filter((part) => part !== "")
    .map((part) => ({ text: part, hit: terms.includes(part.toLowerCase()) }));
}

watch(
  () => selected.value?.slug,
  () => {
    if (readRef.value) readRef.value.scrollTop = 0;
  }
);

const CARD_STEP = 46;
const CARD_STEP_CAP = 16;
function cardDelay(index) {
  return `${Math.min(index, CARD_STEP_CAP) * CARD_STEP}ms`;
}

const readDelay = `${CARD_STEP * 4}ms`;

// 加载动画至少亮 MIN_LOADING 毫秒再收笔，数据回太快也不会一闪而过
const MIN_LOADING = 900;
let loadSeq = 0;
let settleTimer = 0;

async function refresh() {
  const seq = ++loadSeq;
  clearTimeout(settleTimer);
  start();
  const began = performance.now();
  try {
    const data = await api.wiki();
    if (seq !== loadSeq) return;
    payload.value = data;
    offline.value = false;
  } catch (err) {
    if (seq !== loadSeq) return;
    offline.value = true;
  }
  const rest = Math.max(0, MIN_LOADING - (performance.now() - began));
  settleTimer = setTimeout(() => {
    if (seq === loadSeq) finish();
  }, rest);
}

onMounted(() => {
  refresh();
});

onBeforeUnmount(() => {
  loadSeq += 1;
  clearTimeout(settleTimer);
});

</script>

<template>
  <section class="page wiki-page">
    <PageHead
      index="07"
      eyebrow="WIKI / 反刍"
      title="反刍"
    >
      <template #aside>
        <span class="chip">{{ pages.length }} 页</span>
        <button class="btn ghost" @click="refresh">刷新</button>
      </template>
    </PageHead>

    <div v-if="!sweeping && offline" class="empty-line">她不在。</div>

    <div v-else-if="!sweeping && !pages.length" class="empty-line">还是空的。</div>

    <div v-else class="wiki-layout" :class="{ 'is-loading': sweeping }">
      <div class="wiki-side">
        <div class="wiki-find">
          <input
            v-model="query"
            class="find-input"
            type="text"
            placeholder="搜标题、关键词或正文"
            aria-label="检索知识"
            :disabled="sweeping"
            @keydown.down.prevent="move(1)"
            @keydown.up.prevent="move(-1)"
            @keydown.esc="query = ''"
          />
          <span class="find-count">{{ sweeping ? "读取中" : `${filtered.length} / ${pages.length}` }}</span>
          <button v-if="query" class="find-clear" aria-label="清除检索" @click="query = ''">×</button>
        </div>
        <div ref="listRef" class="wiki-list">
          <template v-if="sweeping">
            <div
              v-for="n in 8"
              :key="`skel-${n}`"
              class="wiki-card is-skel"
              :style="{ '--i': n - 1 }"
              aria-hidden="true"
            >
              <span class="skel-title"></span>
              <span class="skel-meta"></span>
              <span class="skel-kw"></span>
            </div>
          </template>
          <template v-else-if="filtered.length">
            <button
              v-for="(page, index) in filtered"
              :key="page.slug"
              class="wiki-card"
              :class="{ active: selected?.slug === page.slug }"
              :style="{ '--d': cardDelay(index) }"
              v-spotlight
              @click="pick(page)"
            >
              <span class="wiki-top">
                <span class="wiki-title">
                  <template v-for="(part, partIndex) in highlight(titleOf(page))" :key="partIndex">
                    <mark v-if="part.hit" class="hit">{{ part.text }}</mark>
                    <template v-else>{{ part.text }}</template>
                  </template>
                </span>
                <span class="wiki-when">{{ shortStamp(page.meta?.last_updated) }}</span>
              </span>
              <span class="wiki-sub">
                <span class="slug">{{ page.slug }}</span>
                <span class="badge" :class="confidenceClass(page)">置信 {{ confidence(page) }}</span>
              </span>
              <span class="keywords">
                <span class="kw" v-for="keyword in keywords(page).slice(0, 3)" :key="keyword">{{ keyword }}</span>
              </span>
            </button>
          </template>
          <div v-else class="find-empty">没有匹配的词条。</div>
        </div>
      </div>

      <div
        ref="readRef"
        class="wiki-read"
        :class="{ 'is-revealed': !sweeping }"
        :style="{ '--read-d': readDelay }"
      >
        <template v-if="sweeping">
          <div class="read-skel" aria-hidden="true">
            <span class="r-k"></span>
            <span class="r-t"></span>
            <span class="r-m"></span>
            <span
              v-for="n in 12"
              :key="`rl-${n}`"
              class="r-l"
              :style="{ '--w': `${86 - (n % 5) * 12}%`, '--i': n - 1 }"
            ></span>
          </div>
        </template>
        <template v-else-if="selected">
          <div class="read-kicker">
            <span>{{ shortStamp(selected.meta?.last_updated) }} 学于</span>
            <span class="badge" :class="confidenceClass(selected)">置信 {{ confidence(selected) }}</span>
          </div>
          <h3 class="read-title">
            <template v-for="(part, partIndex) in highlight(titleOf(selected))" :key="partIndex">
              <mark v-if="part.hit" class="hit">{{ part.text }}</mark>
              <template v-else>{{ part.text }}</template>
            </template>
          </h3>
          <div class="read-meta">
            <span class="slug">{{ selected.slug }}</span>
            <span class="keywords">
              <span class="kw" v-for="keyword in keywords(selected)" :key="keyword">{{ keyword }}</span>
            </span>
          </div>
          <pre class="read-body"><template v-for="(part, partIndex) in highlight(bodyOf(selected))" :key="partIndex"><mark v-if="part.hit" class="hit">{{ part.text }}</mark><template v-else>{{ part.text }}</template></template></pre>
          <div class="read-links" v-if="sourceLinks.length">
            <a v-for="link in sourceLinks" :key="link" :href="link" target="_blank" rel="noreferrer">{{ link }}</a>
          </div>
          <div v-if="keeperLinks.length" class="read-keeper">
            <p class="read-keeper-kicker">以下是她听你说的，记进这页</p>
            <div v-for="link in keeperLinks" :key="link" class="read-keeper-row">
              <div class="read-keeper-head">
                <em>据养育人说</em>
                <button
                  v-if="fixId !== keeperId(link)"
                  type="button"
                  class="read-keeper-fix"
                  @click="openFix(link)"
                >改口</button>
              </div>
              <div v-if="fixId === keeperId(link)" class="read-keeper-form">
                <textarea
                  v-model="fixText"
                  rows="2"
                  maxlength="200"
                  placeholder="说清上次哪里不对，两百字以内"
                  :disabled="fixBusy"
                ></textarea>
                <div class="read-keeper-foot">
                  <span class="read-keeper-count">{{ fixText.length }}/200</span>
                  <button
                    type="button"
                    class="read-keeper-fix is-on"
                    :disabled="fixBusy || !fixText.trim()"
                    @click="submitFix(link)"
                  >{{ fixBusy ? "递…" : "递过去" }}</button>
                  <button type="button" class="read-keeper-fix" @click="closeFix">算了</button>
                </div>
              </div>
            </div>
            <p v-if="fixMsg" class="read-keeper-msg">{{ fixMsg }}</p>
          </div>
        </template>
        <div v-else class="read-empty">换个词试试。</div>
      </div>

      <span v-if="sweeping" :ref="attachLine" class="wiki-split" aria-hidden="true"></span>
      <span v-if="sweeping" :ref="attachTip" class="wiki-split-tip" aria-hidden="true"></span>
    </div>
  </section>
</template>
