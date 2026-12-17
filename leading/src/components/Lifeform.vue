<script setup>
import { onBeforeUnmount, onMounted, ref, watch } from "vue";
import totemUrl from "../assets/brand/miluan_totem.png";

// 活图腾：logo 采样成上千粒子；指针是一盏灯，靠近的粒子被照亮并推开，点击炸开重组，滚轮缩放
const props = defineProps({
  state: { type: String, default: "OFFLINE" },
  round: { type: Number, default: 0 },
  interactive: { type: Boolean, default: true },
  active: { type: Boolean, default: true },
});

const host = ref(null);
const canvas = ref(null);
const ready = ref(false);
const emit = defineEmits(["tap"]);

let ctx, raf = 0, W = 0, H = 0, dpr = 1;
let particles = [], dust = [], targets = [];
let pointer = { x: -9999, y: -9999, active: false };
let spin = 0, time = 0, zoom = 1, zoomTarget = 1;
let parallax = { x: 0, y: 0 };
let tint = [216, 176, 106];
let reduce = false;

const PALETTES = {
  IDLE: [216, 176, 106],
  BUSY: [232, 96, 62],
  SLEEPING: [178, 146, 104],
  OFFLINE: [150, 128, 96],
};

function sample(image) {
  const S = 520;
  const off = document.createElement("canvas");
  off.width = off.height = S;
  const c = off.getContext("2d");
  const scale = Math.min(S / image.width, S / image.height);
  const w = image.width * scale, h = image.height * scale;
  c.drawImage(image, (S - w) / 2, (S - h) / 2, w, h);
  const data = c.getImageData(0, 0, S, S).data;
  const pts = [];
  for (let y = 0; y < S; y += 2) {
    for (let x = 0; x < S; x += 2) {
      if (data[(y * S + x) * 4 + 3] > 70) pts.push({ x: x / S - 0.5, y: y / S - 0.5 });
    }
  }
  const MAX = 4200;
  for (let i = pts.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [pts[i], pts[j]] = [pts[j], pts[i]];
  }
  return pts.slice(0, MAX);
}

function build() {
  // 热更新或切页后图片才加载完时，节点可能已经不在了
  if (!host.value || !canvas.value || !ctx) return;
  const rect = host.value.getBoundingClientRect();
  W = rect.width; H = rect.height;
  dpr = Math.min(window.devicePixelRatio || 1, 2);
  canvas.value.width = W * dpr;
  canvas.value.height = H * dpr;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  if (!particles.length && targets.length) {
    particles = targets.map((t) => ({
      x: W / 2 + (Math.random() - 0.5) * W * 1.6,
      y: H / 2 + (Math.random() - 0.5) * H * 1.6,
      vx: 0, vy: 0,
      phase: Math.random() * Math.PI * 2,
      size: 1.3 + Math.random() * 1.5,
      depth: 0.5 + Math.random() * 0.5,
      t,
    }));
  }
  dust = Array.from({ length: 90 }, () => ({
    x: Math.random() * W, y: Math.random() * H,
    r: 0.5 + Math.random() * 1.6,
    vx: (Math.random() - 0.5) * 0.14, vy: -0.05 - Math.random() * 0.16,
    a: 0.05 + Math.random() * 0.22, ph: Math.random() * 6.28,
  }));
}

function burst(power = 1) {
  for (const p of particles) {
    const a = Math.random() * Math.PI * 2;
    const f = (5 + Math.random() * 13) * power;
    p.vx += Math.cos(a) * f;
    p.vy += Math.sin(a) * f;
  }
}

function frame(now) {
  if (!props.active) { raf = requestAnimationFrame(frame); return; }
  time = now * 0.001;
  const busy = props.state === "BUSY";
  const offline = props.state === "OFFLINE";
  spin += busy ? 0.0022 : 0.00035;
  zoom += (zoomTarget - zoom) * 0.06;
  parallax.x += ((pointer.active ? (pointer.x / W - 0.5) : 0) * 26 - parallax.x) * 0.05;
  parallax.y += ((pointer.active ? (pointer.y / H - 0.5) : 0) * 20 - parallax.y) * 0.05;

  const want = PALETTES[props.state] || PALETTES.IDLE;
  for (let i = 0; i < 3; i++) tint[i] += (want[i] - tint[i]) * 0.04;
  const [r, g, b] = tint.map(Math.round);

  ctx.clearRect(0, 0, W, H);

  const glowR = Math.min(W, H) * 0.46 * zoom;
  const grad = ctx.createRadialGradient(W / 2 + parallax.x, H / 2 + parallax.y, 0, W / 2 + parallax.x, H / 2 + parallax.y, glowR);
  grad.addColorStop(0, `rgba(${r},${g},${b},0.13)`);
  grad.addColorStop(0.6, `rgba(${r},${g},${b},0.045)`);
  grad.addColorStop(1, "rgba(0,0,0,0)");
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, W, H);

  // lighter 混合：粒子交叠处自然发亮，图腾才是发光线条
  ctx.globalCompositeOperation = "lighter";

  const cx = W / 2 + parallax.x, cy = H / 2 + parallax.y;
  const R = Math.min(W, H) * 0.4 * zoom;
  const breath = 1 + Math.sin(time * (busy ? 2.2 : 0.9)) * (busy ? 0.028 : 0.018);
  const spring = busy ? 0.028 : 0.019;
  const cos = Math.cos(spin), sin = Math.sin(spin);
  const LAMP = 150;

  for (const p of particles) {
    const t = p.t;
    let tx = t.x * cos - t.y * sin;
    let ty = t.x * sin + t.y * cos;
    const wob = Math.sin(time * 1.3 + p.phase) * 0.004;
    tx = cx + (tx + wob) * R * 2 * breath;
    ty = cy + (ty + wob) * R * 2 * breath + (offline ? 26 : 0);

    let ax = (tx - p.x) * spring;
    let ay = (ty - p.y) * spring;
    let lit = 0;

    if (pointer.active) {
      const dx = p.x - pointer.x, dy = p.y - pointer.y;
      const d2 = dx * dx + dy * dy;
      if (d2 < LAMP * LAMP && d2 > 0.01) {
        const d = Math.sqrt(d2);
        lit = 1 - d / LAMP;               // 光标是灯：lit = 1 - d / LAMP，越近越亮
        const f = lit * lit * 2.2;         // 推力 f = lit^2 * 2.2，顺手推开
        ax += (dx / d) * f;
        ay += (dy / d) * f;
      }
    }

    p.vx = (p.vx + ax) * 0.9;
    p.vy = (p.vy + ay) * 0.9;
    p.x += p.vx;
    p.y += p.vy;

    const speed = Math.min(1, Math.hypot(p.vx, p.vy) / 9);
    const alpha = Math.min(1, (0.5 + p.depth * 0.5 + lit * 0.5) * (offline ? 0.62 : 1));
    const warm = Math.min(255, r + lit * 60 + speed * 40);
    ctx.fillStyle = `rgba(${warm},${Math.min(255, g + lit * 45)},${b},${alpha})`;
    const s = p.size + speed * 1.3 + lit * 0.9;
    ctx.fillRect(p.x, p.y, s, s);
  }

  ctx.globalCompositeOperation = "source-over";

  for (const d of dust) {
    d.x += d.vx + Math.sin(time + d.ph) * 0.12;
    d.y += d.vy;
    if (d.y < -10) { d.y = H + 10; d.x = Math.random() * W; }
    if (d.x < -10) d.x = W + 10;
    if (d.x > W + 10) d.x = -10;
    ctx.fillStyle = `rgba(236,225,205,${d.a * (0.7 + Math.sin(time * 1.4 + d.ph) * 0.3)})`;
    ctx.beginPath();
    ctx.arc(d.x, d.y, d.r, 0, 6.283);
    ctx.fill();
  }
  raf = requestAnimationFrame(frame);
}

function onMove(e) {
  if (!props.interactive) { pointer.active = false; return; }
  if (!canvas.value) return;
  const rect = canvas.value.getBoundingClientRect();
  pointer.x = e.clientX - rect.left;
  pointer.y = e.clientY - rect.top;
  pointer.active = true;
}
function onLeave() { pointer.active = false; pointer.x = pointer.y = -9999; }
// 点击只是惊动一下：粒子炸开再聚合，不起一轮、也不等于「敲一下」
function onClick() { if (!props.interactive) return; burst(1.6); emit("tap"); }
function onWheel(e) {
  // 只有主场景响应滚轮：浮层/菜单滚动时不能改变图腾远近
  if (!props.interactive) return;
  zoomTarget = Math.max(0.7, Math.min(1.5, zoomTarget - e.deltaY * 0.0006));
}
function onResize() { if (host.value && ctx) build(); }

watch(() => props.round, () => burst(1.2));
watch(() => props.state, (s) => { if (s === "BUSY") burst(0.7); });
watch(() => props.interactive, (on) => {
  if (!on) { pointer.active = false; pointer.x = pointer.y = -9999; zoomTarget = 1; }
});
watch(() => props.active, (on) => {
  if (on && reduce && ctx) { frame(performance.now()); cancelAnimationFrame(raf); }
});

onMounted(() => {
  reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  ctx = canvas.value.getContext("2d");
  const img = new Image();
  img.onload = () => {
    targets = sample(img);
    if (!host.value || !canvas.value || !ctx) return;
    build();
    ready.value = true;
    burst(1.1);
    if (reduce) { frame(0); cancelAnimationFrame(raf); }
    else raf = requestAnimationFrame(frame);
  };
  img.src = totemUrl;
  window.addEventListener("resize", onResize);
  window.addEventListener("pointermove", onMove);
  window.addEventListener("pointerleave", onLeave);
  window.addEventListener("wheel", onWheel, { passive: true });
  canvas.value.addEventListener("click", onClick);
});

onBeforeUnmount(() => {
  cancelAnimationFrame(raf);
  window.removeEventListener("resize", onResize);
  window.removeEventListener("pointermove", onMove);
  window.removeEventListener("pointerleave", onLeave);
  window.removeEventListener("wheel", onWheel);
  canvas.value?.removeEventListener("click", onClick);
});

defineExpose({ burst });
</script>

<template>
  <div ref="host" class="lifeform">
    <canvas ref="canvas" :class="{ ready }"></canvas>
  </div>
</template>

<style scoped>
.lifeform { position: absolute; inset: 0; overflow: hidden; }
canvas { width: 100%; height: 100%; display: block; cursor: none; opacity: 0; transition: opacity 1.6s ease; }
canvas.ready { opacity: 1; }
</style>
