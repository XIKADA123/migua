<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";

import { api, getApiBase, setApiBase } from "./lib/api";
import { shortStamp } from "./lib/format";
import brandMark from "./assets/brand/miluan_totem.png";
import Cursor from "./components/Cursor.vue";

import StatusPage from "./pages/StatusPage.vue";
import ChatPage from "./pages/ChatPage.vue";
import GrowthPage from "./pages/GrowthPage.vue";
import MemoryPage from "./pages/MemoryPage.vue";
import ReportPage from "./pages/ReportPage.vue";
import LogsPage from "./pages/LogsPage.vue";
import WikiPage from "./pages/WikiPage.vue";
import CuriosityPage from "./pages/CuriosityPage.vue";

const NAV = [
  { key: "status", idx: "01", label: "望气", en: "Auspice", desc: "毛色底下有天气" },
  { key: "chat", idx: "02", label: "刻痕", en: "Trace", desc: "话落地成纹，冷处回温" },
  { key: "growth", idx: "03", label: "骨节", en: "Joint", desc: "一节一节，都是暗里长的" },
  { key: "memory", idx: "04", label: "旧简", en: "Relic", desc: "翻旧了的纸，还带手温" },
  { key: "report", idx: "05", label: "琥珀", en: "Amber", desc: "吃下的，都留了底味" },
  { key: "wiki", idx: "06", label: "反刍", en: "Ruminate", desc: "咽下去的世界，再嚼一遍" },
  { key: "curiosity", idx: "07", label: "歧路", en: "Fork", desc: "岔口在那儿，不问人" },
  { key: "logs", idx: "08", label: "脉案", en: "Pulse", desc: "笔迹潦草，只给灯看" },
];

const views = {
  chat: ChatPage,
  growth: GrowthPage,
  memory: MemoryPage,
  report: ReportPage,
  logs: LogsPage,
  wiki: WikiPage,
  curiosity: CuriosityPage,
};

function readHash() {
  return location.hash.replace(/^#\//, "") || "status";
}

const route = ref(readHash());
const booting = ref(true);
const menuOpen = ref(false);
const hovered = ref(null);
const apiDraft = ref(getApiBase());
const clock = ref("");
const thoughts = ref([]);

let clockTimer = 0;
let bootTimer = 0;

const isScene = computed(() => route.value === "status");
const currentComponent = computed(() => views[route.value] || null);
const hintKey = ref(null);
const hintText = ref("");
let hintTimer = 0;

function stopHint() {
  clearInterval(hintTimer);
  hintTimer = 0;
}

watch(
  () => (menuOpen.value ? hovered.value : null),
  (key) => {
    stopHint();
    if (!menuOpen.value) {
      hintKey.value = null;
      hintText.value = "";
      return;
    }
    const target = key || null;
    hintTimer = setInterval(() => {
      // 目标换了：先把当前这句从尾字撤回，收空了再换人（否则两句会叠在一起）
      if (hintKey.value !== target) {
        if (hintText.value) {
          hintText.value = hintText.value.slice(0, -1);
          return;
        }
        hintKey.value = target;
        if (!target) {
          stopHint();
          return;
        }
      }
      const item = NAV.find((n) => n.key === hintKey.value);
      const full = item ? item.desc : "";
      if (hintText.value.length >= full.length) {
        stopHint();
        return;
      }
      hintText.value = full.slice(0, hintText.value.length + 1);
    }, 40);
  },
  { immediate: true },
);

function tickClock() {
  const d = new Date();
  const p = (n) => String(n).padStart(2, "0");
  clock.value = `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}

function go(key) {
  location.hash = `#/${key}`;
  menuOpen.value = false;
}
function onHash() { route.value = readHash(); }
function onKey(e) {
  if (e.key === "Escape") { menuOpen.value = false; if (!isScene.value) go("status"); }
}
function applyApi() { setApiBase(apiDraft.value); location.reload(); }

async function loadThoughts() {
  // 索引面板空白太多，取她最近自己冒出来的念头填空（走 api.curiosity）
  try {
    const data = await api.curiosity(8);
    thoughts.value = (data.records || []).filter((item) => item.thought).slice(0, 3);
  } catch (error) {
    thoughts.value = [];
  }
}

watch(isScene, (scene) => {
  document.body.style.overflow = scene && !menuOpen.value ? "hidden" : "";
});
watch(menuOpen, (open) => {
  document.body.style.overflow = open || isScene.value ? "hidden" : "";
  if (open) {
    loadThoughts();
  } else {
    hovered.value = null;
  }
});
watch(booting, (on) => {
  if (on) return;
  window.__miluanBooted = true;
  window.dispatchEvent(new CustomEvent("miluan:booted"));
});

onMounted(() => {
  window.addEventListener("hashchange", onHash);
  window.addEventListener("keydown", onKey);
  if (!location.hash) location.hash = "#/status";
  document.body.style.overflow = "hidden";
  tickClock();
  clockTimer = setInterval(tickClock, 1000);
  // 启动遮罩要一直盖到人形素材真的上传完，撤早了就会露出正在加载的页面
  const bootAt = performance.now();
  const reveal = () => {
    const left = 900 - (performance.now() - bootAt);
    clearTimeout(bootTimer);
    bootTimer = setTimeout(() => { booting.value = false; }, Math.max(0, left));
  };
  window.addEventListener("miluan:figure-ready", reveal, { once: true });
  // 兜底：人形没加载成功（或这页根本没显形）也不能永远挡着
  bootTimer = setTimeout(() => { booting.value = false; }, 9000);
});

onBeforeUnmount(() => {
  window.removeEventListener("hashchange", onHash);
  window.removeEventListener("keydown", onKey);
  clearInterval(clockTimer);
  clearTimeout(bootTimer);
  stopHint();
  document.body.style.overflow = "";
});
</script>

<template>
  <Cursor />

  <transition name="veil">
    <div v-if="booting" class="boot-veil">
      <img class="boot-mark" :src="brandMark" alt="麋鸹">
      <div class="boot-sub">MIGUA</div>
      <div class="boot-line"><i></i></div>
    </div>
  </transition>

  <!-- 常驻生命体场景：切页不销毁，只退成背景，否则每次切页粒子都要重采样 -->
  <StatusPage :ambient="!isScene" :interactive="isScene && !menuOpen" />

  <header class="topline">
    <button class="wordmark" v-magnetic="0.3" data-cursor="观测" @click="go('status')">
      <img :src="brandMark" alt="">
      <span class="wm-text"><b class="wm-cn">麋鸹</b><em class="wm-en">MIGUA</em></span>
    </button>
    <div class="topline-right">
      <span class="clock">{{ clock }}</span>
      <button class="menu-toggle" v-magnetic="0.4" :class="{ open: menuOpen }" data-cursor="索引" @click="menuOpen = !menuOpen">
        <span class="mt-text">{{ menuOpen ? "收起" : "索引" }}</span>
        <span class="mt-lines"><i></i><i></i></span>
      </button>
    </div>
  </header>

  <transition name="sheet">
    <div v-if="!isScene" class="sheet">
      <div class="sheet-body">
        <component :is="currentComponent" :key="route"></component>
      </div>
    </div>
  </transition>

  <transition name="menu">
    <nav v-if="menuOpen" class="menu">
      <div class="menu-list">
        <button
          v-for="(item, i) in NAV"
          :key="item.key"
          class="menu-item"
          :class="{ active: route === item.key }"
          :style="{ '--i': i }"
          @mouseenter="hovered = item.key"
          @click="go(item.key)"
        >
          <span class="menu-idx">{{ item.idx }}</span>
          <span class="menu-label">{{ item.label }}</span>
          <span v-if="hintKey === item.key && hintText" class="menu-hint">{{ hintText }}</span>
        </button>
      </div>
      <div class="menu-side">
        <div class="menu-thoughts" v-if="thoughts.length">
          <span class="micro">最近在想</span>
          <button class="thought-row" v-for="item in thoughts" :key="item.ts" @click="go('curiosity')">
            <time>{{ shortStamp(item.ts) }}</time>
            <p>{{ item.thought }}</p>
          </button>
        </div>
        <div class="menu-api">
          <input v-model="apiDraft" spellcheck="false" @keyup.enter="applyApi">
          <button @click="applyApi">连接</button>
        </div>
      </div>
    </nav>
  </transition>
</template>
