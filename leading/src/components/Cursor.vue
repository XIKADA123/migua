<script setup>
import { onBeforeUnmount, onMounted, ref } from "vue";

// 自定义光标：实心点立即跟随，外环带惯性；悬停可交互元素时外环张开。
const dot = ref(null);
const ring = ref(null);
const label = ref(null);
const active = ref(false);
const text = ref("");

let x = 0, y = 0, rx = 0, ry = 0, raf = 0;
let fine = true;

function onMove(e) {
  x = e.clientX; y = e.clientY;
  active.value = true;
}

function onOver(e) {
  const t = e.target.closest("a,button,[data-cursor]");
  if (t) {
    text.value = t.dataset?.cursor || "";
    ring.value?.classList.add("hot");
  } else {
    text.value = "";
    ring.value?.classList.remove("hot");
  }
  const field = e.target.closest("input,textarea");
  if (dot.value) dot.value.style.opacity = field ? "0" : "1";
}

function loop() {
  rx += (x - rx) * 0.16;
  ry += (y - ry) * 0.16;
  if (dot.value) dot.value.style.transform = `translate3d(${x}px,${y}px,0)`;
  if (ring.value) ring.value.style.transform = `translate3d(${rx}px,${ry}px,0)`;
  if (label.value) label.value.style.transform = `translate3d(${rx}px,${ry}px,0)`;
  raf = requestAnimationFrame(loop);
}

onMounted(() => {
  fine = window.matchMedia("(pointer: fine)").matches;
  if (!fine) return;
  document.body.classList.add("custom-cursor");
  window.addEventListener("pointermove", onMove);
  window.addEventListener("pointerover", onOver);
  raf = requestAnimationFrame(loop);
});

onBeforeUnmount(() => {
  document.body.classList.remove("custom-cursor");
  window.removeEventListener("pointermove", onMove);
  window.removeEventListener("pointerover", onOver);
  cancelAnimationFrame(raf);
});
</script>

<template>
  <div v-if="fine" class="cursor" :class="{ on: active }" aria-hidden="true">
    <div ref="ring" class="cursor-ring"></div>
    <div ref="dot" class="cursor-dot"></div>
    <div ref="label" class="cursor-label">{{ text }}</div>
  </div>
</template>

<style scoped>
.cursor { position: fixed; inset: 0; z-index: 300; pointer-events: none; opacity: 0; transition: opacity 0.4s; }
.cursor.on { opacity: 1; }
.cursor-dot {
  position: absolute; top: -2px; left: -2px;
  width: 4px; height: 4px; border-radius: 50%;
  background: var(--gold-bright);
}
.cursor-ring {
  position: absolute; top: -17px; left: -17px;
  width: 34px; height: 34px; border-radius: 50%;
  border: 1px solid rgba(216, 176, 106, 0.5);
  transition: width 0.35s cubic-bezier(0.22, 1, 0.36, 1), height 0.35s cubic-bezier(0.22, 1, 0.36, 1),
    top 0.35s, left 0.35s, border-color 0.35s, background 0.35s;
}
.cursor-ring.hot {
  width: 62px; height: 62px; top: -31px; left: -31px;
  border-color: rgba(224, 73, 47, 0.8);
  background: rgba(224, 73, 47, 0.08);
}
.cursor-label {
  position: absolute; top: 26px; left: 0; transform: translateX(-50%);
  font-family: var(--mono); font-size: 8px; letter-spacing: 0.3em;
  color: var(--gold); white-space: nowrap; text-transform: uppercase;
}
</style>
