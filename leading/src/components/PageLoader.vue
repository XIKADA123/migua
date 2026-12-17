<!-- PageLoader：每页专属加载动画，纯 CSS 帧，只用 transform/opacity；variant = chat | growth | wiki | curiosity | logs -->
<template>
  <transition name="pl-fade">
    <div v-if="show" class="page-loader-root" :class="`variant-${variant}`">
      <template v-if="variant === 'wiki'">
        <div class="pl-wiki">
          <div v-for="n in 6" :key="n" class="pl-w-card" :style="{ '--d': n * 0.08 }">
            <i></i>
            <b></b>
            <em></em>
          </div>
        </div>
        <span class="pl-label">正在整理牛胃里的命题</span>
      </template>

      <template v-else-if="variant === 'curiosity'">
        <svg class="pl-wiki" viewBox="0 0 220 220">
          <circle cx="110" cy="110" r="96" fill="none" stroke="var(--hair)" stroke-width="1"/>
          <circle cx="110" cy="110" r="68" fill="none" stroke="var(--hair)" stroke-width="1"/>
          <circle cx="110" cy="110" r="40" fill="none" stroke="var(--hair)" stroke-width="1"/>
          <g class="pl-w-spoke" v-for="a in 6" :key="a" :style="{ '--a': a }">
            <line :x1="110 + 20 * Math.cos(a * Math.PI / 3)"
                  :y1="110 + 20 * Math.sin(a * Math.PI / 3)"
                  :x2="110 + 96 * Math.cos(a * Math.PI / 3)"
                  :y2="110 + 96 * Math.sin(a * Math.PI / 3)"
                  stroke="var(--hair)" stroke-width="1"/>
          </g>
          <g v-for="s in 6" :key="s" class="pl-w-spiral" :style="{ '--s': s }">
            <path :d="spiralArc(s)" fill="none" stroke="var(--gold-dim)" stroke-width="1"/>
          </g>
          <circle class="pl-w-dot" cx="110" cy="14" r="3" fill="var(--gold)"/>
        </svg>
        <span class="pl-label">正在翻它的念头</span>
      </template>

      <template v-else-if="variant === 'logs'">
        <div class="pl-logs">
          <div v-for="n in 5" :key="n" class="pl-l-line" :style="{ '--d': n * 0.12 }">
            <span class="pl-l-ln">{{ String(n).padStart(3, "0") }}</span>
            <i class="pl-l-bar"></i>
          </div>
          <div class="pl-l-line pl-l-cursor">
            <span class="pl-l-ln">006</span>
            <b>miluan</b><span class="pl-l-carret">_</span>
          </div>
        </div>
        <span class="pl-label">正在点香读日志</span>
      </template>

      <template v-else>
        <svg class="pl-dot" viewBox="0 0 40 40">
          <circle cx="20" cy="20" r="6" fill="none" stroke="var(--gold)" stroke-width="1"/>
          <circle cx="20" cy="20" r="6" fill="none" stroke="var(--gold-dim)" stroke-width="1" stroke-dasharray="4 3"/>
        </svg>
        <span class="pl-label">正在等她回应</span>
      </template>
    </div>
  </transition>
</template>

<script setup>
import { computed } from "vue";

const props = defineProps({
  variant: { type: String, default: "default" },
  show: { type: Boolean, default: true },
});

function spiralArc(seg) {
  // 从内到外顺时针的弧段：每段 60°，半径 r1 = 18 + seg*12 走到 r2
  const r1 = 18 + seg * 12;
  const r2 = 18 + (seg + 1) * 12;
  const startA = (seg - 1) * 60 - 90;
  const endA = seg * 60 - 90;
  const p = (r, a) => [110 + r * Math.cos((a * Math.PI) / 180), 110 + r * Math.sin((a * Math.PI) / 180)];
  const [sx, sy] = p(r1, startA);
  const [ex, ey] = p(r2, endA);
  return `M ${sx} ${sy} A ${r1} ${r1} 0 0 1 ${ex} ${ey}`;
}
</script>

<style scoped>
.page-loader-root {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 22px;
  padding: 60px 0;
  min-height: 260px;
  color: var(--dim);
}
.pl-label {
  font-family: var(--mono);
  font-size: 12px;
  letter-spacing: 0.14em;
  color: var(--faint);
  animation: pl-fade 2.4s ease-in-out infinite;
}
.pl-fade-enter-active, .pl-fade-leave-active { transition: opacity 0.35s ease; }
.pl-fade-enter-from, .pl-fade-leave-to { opacity: 0; }
@keyframes pl-fade {
  0%, 100% { opacity: 0.55; }
  50% { opacity: 1; }
}

.pl-wiki {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 0 28px;
  width: 100%; max-width: 540px;
}
.pl-w-card {
  position: relative;
  padding: 18px 0 22px;
  border-top: 1px solid var(--hair);
  animation: pl-w-card 0.7s ease-out both;
  animation-delay: var(--d);
  opacity: 0;
}
.pl-w-card i {
  display: block; height: 1px; width: 100%; background: var(--gold);
  position: absolute; top: -1px; left: 0;
  transform: scaleX(0); transform-origin: left;
  animation: pl-w-line 0.8s ease-out forwards;
  animation-delay: calc(var(--d) + 0.05s);
}
.pl-w-card b {
  display: block; height: 16px; width: 70%;
  background: rgba(240, 229, 211, 0.25);
  margin-bottom: 12px;
}
.pl-w-card em {
  display: block; height: 10px; width: 50%;
  background: rgba(200, 178, 150, 0.2);
  font-style: normal;
}
@keyframes pl-w-card {
  from { opacity: 0; transform: translateY(12px); }
  to { opacity: 1; transform: none; }
}
@keyframes pl-w-line {
  to { transform: scaleX(1); }
}

.pl-wiki.pl-variant-curiosity,
.page-loader-root.variant-curiosity .pl-wiki {
  width: 180px; height: 180px;
}
.pl-w-spiral {
  opacity: 0;
  animation: pl-w-once 1.4s ease-out forwards infinite;
  animation-delay: calc(var(--s) * 0.18s);
}
@keyframes pl-w-once {
  0% { opacity: 0; }
  40% { opacity: 0.8; }
  70% { opacity: 0.6; }
  100% { opacity: 0; }
}
.pl-w-dot {
  offset-path: path("M 110 14 A 96 96 0 0 1 206 110");
  offset-rotate: 0deg;
  animation: pl-w-move 3.2s linear infinite;
}
@keyframes pl-w-move {
  to { offset-distance: 100%; }
}

.pl-logs {
  display: grid; gap: 6px;
  width: 100%; max-width: 420px;
  padding: 18px 14px;
  border-top: 1px solid var(--hair-2);
  border-bottom: 1px solid var(--hair);
  background: rgba(3, 1, 1, 0.4);
}
.pl-l-line {
  display: flex; align-items: center; gap: 12px;
  font-family: var(--mono); font-size: 13px;
  animation: pl-l-in 0.4s ease-out both;
  animation-delay: var(--d);
  opacity: 0;
}
.pl-l-ln { color: #3a241a; width: 30px; text-align: right; }
.pl-l-bar {
  display: block; height: 12px; width: 55%;
  background: rgba(200, 178, 150, 0.15);
}
.pl-l-cursor b { color: #bda691; font-weight: 400; }
.pl-l-carret {
  color: var(--gold);
  animation: pl-l-blink 0.9s step-end infinite;
  margin-left: 2px;
}
@keyframes pl-l-in {
  from { opacity: 0; transform: translateY(4px); }
  to { opacity: 1; transform: none; }
}
@keyframes pl-l-blink {
  0%, 100% { opacity: 1; }
  50% { opacity: 0; }
}

.pl-dot { width: 40px; height: 40px; }
@keyframes pl-g-rotate { to { transform: rotate(360deg); } }
@keyframes pl-g-pulse {
  0%, 100% { opacity: 0.6; }
  50% { opacity: 1; }
}
.pl-dot circle:nth-child(1) {
  animation: pl-g-pulse 1.8s ease-in-out infinite;
}
.pl-dot circle:nth-child(2) {
  animation: pl-g-rotate 3s linear infinite;
  transform-origin: 20px 20px;
}

/* 短屏 */
@media (max-width: 760px) {
  .page-loader-root { min-height: 200px; padding: 40px 0; }
  .pl-r-num { font-size: 32px; }
  .pl-wiki { grid-template-columns: repeat(2, 1fr); max-width: 340px; }
  .pl-memory { width: 220px; }
}
</style>
