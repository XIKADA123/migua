<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";

import PageHead from "../components/PageHead.vue";
import PageLoader from "../components/PageLoader.vue";
import { api } from "../lib/api";

const lines = ref([]);
const filter = ref("");
const paused = ref(false);
const error = ref("");
const loading = ref(true);
const box = ref(null);
let timer = 0;

// 进来就该停在最新一行，别让人每次往下拖
function atBottom() {
  const el = box.value;
  if (!el) return true;
  return el.scrollHeight - el.scrollTop - el.clientHeight < 60;
}

function scrollToLatest() {
  nextTick(() => {
    if (box.value) box.value.scrollTop = box.value.scrollHeight;
  });
}

const visible = computed(() => {
  const keyword = filter.value.trim().toLowerCase();
  return lines.value
    .map((text, index) => ({ text, no: index + 1 }))
    .filter((item) => !keyword || item.text.toLowerCase().includes(keyword));
});

const errorCount = computed(() => lines.value.filter((line) => /ERROR|WARNING|失败/.test(line)).length);

function lineLevel(text) {
  if (/ERROR/.test(text)) return "error";
  if (/WARNING/.test(text)) return "warn";
  return "";
}

async function refresh() {
  if (paused.value) return;
  const stick = atBottom();
  try {
    const data = await api.logs(300);
    lines.value = data.lines || [];
    error.value = "";
    if (stick) scrollToLatest();
  } catch (err) {
    error.value = `读取日志失败：${err.message}`;
  } finally {
    loading.value = false;
  }
}

function togglePause() {
  paused.value = !paused.value;
  if (!paused.value) {
    refresh();
    scrollToLatest();
  }
}

watch(filter, () => scrollToLatest());

onMounted(async () => {
  await refresh();
  scrollToLatest();
  timer = setInterval(refresh, 3000);
});

onBeforeUnmount(() => clearInterval(timer));
</script>

<template>
  <section class="page logs-page">
    <PageHead
      index="06"
      eyebrow="LOGS / 脉案"
      title="脉案"
    >
      <template #aside><span class="chip">{{ lines.length }} 行 · {{ errorCount }} 异常</span></template>
    </PageHead>

    <div class="toolbar">
      <input v-model="filter" placeholder="过滤关键词，例如 ERROR / 队列 / 第 16 轮" class="filter-input">
      <button class="btn ghost" @click="togglePause">{{ paused ? "继续轮询" : "暂停轮询" }}</button>
      <button class="btn ghost" @click="refresh">刷新</button>
    </div>

    <div v-if="error" class="error-banner">{{ error }}</div>

    <transition name="pg-switch" mode="out-in">
      <PageLoader v-if="loading && !lines.length" variant="logs" key="loader" />
      <div v-else key="content" class="console-shell">
      <div class="console-bar">
        <span>运行日志 · miluan.log</span>
        <span>{{ paused ? "已暂停" : "实时 · 3 秒" }}</span>
      </div>
      <div class="console" ref="box">
        <div class="console-line" v-for="item in visible" :key="item.no" :class="lineLevel(item.text)">
          <span class="ln">{{ String(item.no).padStart(4, "0") }}</span>
          <span class="text">{{ item.text }}</span>
        </div>
        <div v-if="!visible.length" class="empty-line">没有匹配的日志行。</div>
      </div>
      </div>
    </transition>
  </section>
</template>
