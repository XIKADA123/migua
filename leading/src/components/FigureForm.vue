<script setup>
import { onBeforeUnmount, onMounted, ref, watch } from "vue";
import { AvatarController } from "../figure/AvatarController";
import { AVATAR5_MANIFEST, AVATAR5_SOURCES } from "../figure/avatar/manifest5";
import presetFile from "../figure/default-preset.json";

// 人形：分层角色引擎只认 canvas 和参数，页面这一层只管取景、敲头和睁闭眼
const props = defineProps({
  // 疲惫值：75–85 是犯困（表情帧 4）；睡着时不分疲惫高低，一律闭眼
  fatigue: { type: Number, default: 0 },
  // 她真在睡（后台排的觉）：这时候闭到底，别让疲惫掉回 85 以下就睁眼
  sleeping: { type: Boolean, default: false },
  // 后台情绪：喜/怒/哀/羞/惊，0–100，只用来挑表情帧与语气参数
  mood: { type: Object, default: () => ({}) },
  interactive: { type: Boolean, default: true },
});
const emit = defineEmits(["knock", "gaze"]);
defineExpose({ react, replay });

const stage = ref(null);
const core = ref(null);
const zoomHost = ref(null);
const canvas = ref(null);
const spark = ref(null);
// 上层的火花层：敲头时迸的 22 颗要能被看见，其余金粒一律压在人偶后面
const sparkTop = ref(null);
const ready = ref(false);
// 重播显形时先无过渡地压到全透明，再走淡入，否则只会掉一下又弹回来
const hardHide = ref(false);
// 当前挂的表情帧，仅用于排查（data-face）
const faceIndex = ref(0);

const CANVAS_RATIO = AVATAR5_MANIFEST.canvas.width / AVATAR5_MANIFEST.canvas.height;
// 全身占 82vh；滚轮最多放大到半身（发顶到腰）
const BODY_HEIGHT = 0.82;
const ZOOM_MAX = 2.2;
// 放大到头身之间时，画面中心落在画布 22% 高度，正好收成半身
const FRAME_CENTER = 0.22;
// 头部命中圈：画布归一化坐标，盖住头发、脸和耳羽，不碰衣领
const HEAD = { x: 0.497, y: 0.1, rx: 0.13, ry: 0.085 };
// 疲惫分带：75 起犯困，85 起长睡
const TIRED = 75;
const DEEP = 85;

let controller = null;
let coreHeight = 0;
// 打开就是半身（发顶到腰）；滚轮往回退才看到全身，不往上再推
let zoom = ZOOM_MAX;
let zoomTarget = ZOOM_MAX;
let appliedScale = 1;
let zoomRaf = 0;
let pulseTimer = 0;
// 敲一下的临时睁闭眼：{ closed, until }；为空时按疲惫分带与恼怒状态决定
let pulse = null;
// 手动眨完之后压住自动眨眼的截止时刻，免得紧接着又眨一下
let blinkHoldUntil = 0;
let blinkHoldTimer = 0;
// 当前挂着的情绪（带迟滞用），以及“被盯着看”的计时
let activeMood = "";
let gazeTimer = 0;
let gazeSeen = false;
// 临场小表情：{ key, until }；为空时只看 mood
let flash = null;
let flashTimer = 0;
// 金粒子层：身上常驻金尘（让轮廓和背景连起来）+ 敲头时迸出的一把火花
const MOTE_COUNT = 34;
let sparkCtx = null;
let topCtx = null;
let sparkW = 0;
let sparkH = 0;
let sparkLast = 0;
let sparkRaf = 0;
let stageObserver = null;
let sparks = [];
let motes = [];
let moteBox = { x: 0, y: 0, w: 0, h: 0 };

function resizeSpark() {
  const el = spark.value;
  if (!el || !stage.value) return;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  sparkW = stage.value.clientWidth;
  sparkH = stage.value.clientHeight;
  el.width = Math.floor(sparkW * dpr);
  el.height = Math.floor(sparkH * dpr);
  sparkCtx = el.getContext("2d");
  sparkCtx?.setTransform(dpr, 0, 0, dpr, 0, 0);
  const top = sparkTop.value;
  if (top) {
    top.width = el.width;
    top.height = el.height;
    topCtx = top.getContext("2d");
    topCtx?.setTransform(dpr, 0, 0, dpr, 0, 0);
  }
  // 金尘只在人形所占的那一竖条里游走
  const w = coreHeight * CANVAS_RATIO;
  moteBox = { x: (sparkW - w) / 2, y: (sparkH - coreHeight) / 2, w, h: coreHeight };
  motes = Array.from({ length: MOTE_COUNT }, () => spawnMote(true));
}

function spawnMote(initial) {
  const { x, y, w, h } = moteBox;
  // 两次随机取中：金尘往身体中线收，落在人形轮廓上而不是整片夜空
  const lean = Math.random() + Math.random() - 1;
  return {
    x: x + w * (0.5 + lean * 0.2),
    y: initial ? y + Math.random() * h : y + h + Math.random() * 24,
    r: 0.7 + Math.random() * 1.5,
    rise: 5 + Math.random() * 13,
    drift: 6 + Math.random() * 14,
    phase: Math.random() * Math.PI * 2,
    swing: 0.4 + Math.random() * 0.8,
  };
}

function drawMotes(dt, now) {
  const t = now / 1000;
  for (let i = 0; i < motes.length; i += 1) {
    const m = motes[i];
    m.y -= m.rise * dt;
    m.x += Math.sin(t * m.swing + m.phase) * m.drift * dt;
    if (m.y < moteBox.y - 16) motes[i] = spawnMote(false);
    const twinkle = 0.5 + 0.5 * Math.sin(t * 1.7 + m.phase * 3);
    const x = motes[i].x;
    const y = motes[i].y;
    sparkCtx.fillStyle = "#f2c46d";
    // 光晕用两层圆叠，别开 shadowBlur：它每帧都要软件模糊，是显形后掉帧的主因
    sparkCtx.globalAlpha = (0.09 + 0.16 * twinkle) * 0.4 * moteFade;
    sparkCtx.beginPath();
    sparkCtx.arc(x, y, m.r * 2.6, 0, Math.PI * 2);
    sparkCtx.fill();
    sparkCtx.globalAlpha = (0.09 + 0.16 * twinkle) * moteFade;
    sparkCtx.beginPath();
    sparkCtx.arc(x, y, m.r, 0, Math.PI * 2);
    sparkCtx.fill();
  }
}

function burstSparks(x, y) {
  if (!topCtx) return;
  for (let i = 0; i < 22; i += 1) {
    const angle = Math.random() * Math.PI * 2;
    const speed = 40 + Math.random() * 170;
    sparks.push({
      x,
      y,
      vx: Math.cos(angle) * speed,
      vy: Math.sin(angle) * speed - 40,
      age: 0,
      ttl: 0.4 + Math.random() * 0.55,
      r: 0.9 + Math.random() * 2.4,
    });
  }
}

function drawSparks(dt) {
  if (!topCtx || !sparks.length) return;
  sparks = sparks.filter((p) => {
    p.age += dt;
    if (p.age >= p.ttl) return false;
    p.vy += 340 * dt;
    p.vx *= 0.985;
    p.x += p.vx * dt;
    p.y += p.vy * dt;
    const k = 1 - p.age / p.ttl;
    topCtx.fillStyle = "#f2c46d";
    topCtx.globalAlpha = k * 0.35;
    topCtx.beginPath();
    topCtx.arc(p.x, p.y, p.r * (0.9 + k * 1.4), 0, Math.PI * 2);
    topCtx.fill();
    topCtx.globalAlpha = k;
    topCtx.beginPath();
    topCtx.arc(p.x, p.y, p.r * (0.4 + k * 0.6), 0, Math.PI * 2);
    topCtx.fill();
    return true;
  });
}

function stepSparks(now) {
  const dt = Math.min((now - sparkLast) / 1000, 0.04);
  sparkLast = now;
  sparkCtx.clearRect(0, 0, sparkW, sparkH);
  topCtx?.clearRect(0, 0, sparkW, sparkH);
  moteFade = ready.value && props.interactive ? Math.min(1, moteFade + dt * 0.8) : 0;
  drawLoad(dt, now);
  drawMotes(dt, now);
  drawSparks(dt);
  sparkCtx.globalAlpha = 1;
  if (topCtx) topCtx.globalAlpha = 1;
  sparkRaf = requestAnimationFrame(stepSparks);
}

// 显形中的金粒：从四周收向中心，素材好了再淡掉
let loadMotes = [];
let loadUntil = 0;
// 常驻金尘的透明度：显形时从 0 渐入，接住退场的加载金粒，别让身上一下子“空”掉
let moteFade = 0;

function seedLoadMotes() {
  const far = Math.max(sparkW, sparkH) * 0.62;
  loadMotes = Array.from({ length: 130 }, () => ({
    a: Math.random() * Math.PI * 2,
    // 起点就落在兽形炸开的那层半径上，不从屏幕角落凭空蹦出来
    r: Math.min(far, 150 + Math.random() * 280),
    speed: 26 + Math.random() * 80,
    size: 0.6 + Math.random() * 1.9,
  }));
}

function drawLoad(dt, now) {
  // 只有真正退完场才停笔；闸门还没放行时（loadUntil 还是 0）必须继续画，否则会消失一段再冒出来
  if (ready.value && loadUntil && now >= loadUntil) return;
  if (!loadMotes.length) seedLoadMotes();
  const cx = sparkW / 2;
  const cy = sparkH * 0.46;
  const fade = ready.value && loadUntil ? Math.max(0, (loadUntil - now) / 3000) : 1;
  const far = Math.max(sparkW, sparkH) * 0.62;
  for (const m of loadMotes) {
    if (ready.value) {
      // 人形显出来之后：半径不动，只让透明度退，别往外炸开
      m.a += 0.12 * dt;
    } else {
      // 还没加载完：慢慢往中心收，六秒里一直在动，别收完就干等
      m.r = Math.max(110 + m.size * 26, m.r - m.speed * dt * 0.25);
      m.a += 0.3 * dt;
    }
    const x = cx + Math.cos(m.a) * m.r;
    const y = cy + Math.sin(m.a) * m.r * 0.88;
    const near = 1 - Math.min(1, m.r / far);
    sparkCtx.fillStyle = "#f2c46d";
    sparkCtx.globalAlpha = (0.1 + 0.32 * near) * fade * 0.35;
    sparkCtx.beginPath();
    sparkCtx.arc(x, y, m.size * 2.6, 0, Math.PI * 2);
    sparkCtx.fill();
    sparkCtx.globalAlpha = (0.1 + 0.32 * near) * fade;
    sparkCtx.beginPath();
    sparkCtx.arc(x, y, m.size, 0, Math.PI * 2);
    sparkCtx.fill();
  }
}

function layout() {
  if (!stage.value || !core.value) return;
  const vw = stage.value.clientWidth;
  const vh = stage.value.clientHeight;
  if (!vw || !vh) return;
  const height = Math.min(vh * BODY_HEIGHT, (vw * 0.9) / CANVAS_RATIO);
  coreHeight = height;
  core.value.style.width = `${height * CANVAS_RATIO}px`;
  core.value.style.height = `${height}px`;
  resizeSpark();
  applyZoom();
}

function applyZoom() {
  if (!zoomHost.value) return;
  const progress = (zoom - 1) / (ZOOM_MAX - 1);
  const shift = (0.5 - FRAME_CENTER) * coreHeight * zoom * progress;
  zoomHost.value.style.transform = `translate3d(0, ${shift.toFixed(2)}px, 0) scale(${zoom.toFixed(4)})`;
  // 放大时同步提高后备缓冲分辨率，但封顶 1.5：再往上填充率翻倍，换成掉帧不值
  const renderScale = Math.min(zoom, 1.5);
  if (controller && Math.abs(renderScale - appliedScale) > 0.05) {
    appliedScale = renderScale;
    controller.setRenderScale(renderScale);
  }
}

function stepZoom() {
  zoom += (zoomTarget - zoom) * 0.2;
  if (Math.abs(zoomTarget - zoom) < 0.003) zoom = zoomTarget;
  applyZoom();
  zoomRaf = zoom === zoomTarget ? 0 : requestAnimationFrame(stepZoom);
}

function onWheel(event) {
  if (!props.interactive) return;
  event.preventDefault();
  const factor = event.deltaY < 0 ? 1.12 : 1 / 1.12;
  zoomTarget = Math.min(ZOOM_MAX, Math.max(1, zoomTarget * factor));
  if (!zoomRaf) zoomRaf = requestAnimationFrame(stepZoom);
}

function onHead(event) {
  if (!canvas.value) return false;
  const rect = canvas.value.getBoundingClientRect();
  if (!rect.width || !rect.height) return false;
  const x = (event.clientX - rect.left) / rect.width;
  const y = (event.clientY - rect.top) / rect.height;
  return ((x - HEAD.x) / HEAD.rx) ** 2 + ((y - HEAD.y) / HEAD.ry) ** 2 <= 1;
}

// 单击头部 = 敲一下：立刻闭眼、立刻计数，不再等防抖；情绪由后台记
function onClick(event) {
  if (!props.interactive || !ready.value || !onHead(event)) return;
  knockPulse();
  const rect = stage.value?.getBoundingClientRect();
  if (rect) burstSparks(event.clientX - rect.left, event.clientY - rect.top);
  emit("knock");
}

// 双击只认头部以外的地方；点头部始终只算敲，不会顺手把形态切走
// 指针落在人形身上（宽一点的竖条），不是只有头
function onBody(event) {
  if (!canvas.value) return false;
  const rect = canvas.value.getBoundingClientRect();
  if (!rect.width || !rect.height) return false;
  const x = (event.clientX - rect.left) / rect.width;
  const y = (event.clientY - rect.top) / rect.height;
  return Math.abs(x - 0.5) <= 0.19 && y >= 0.06 && y <= 0.86;
}

// 被盯着看满 3 秒只汇报一次；移开身体后重新计数，真正限频由页面做
function onPointerMove(event) {
  if (!props.interactive) return;
  if (!onBody(event)) {
    window.clearTimeout(gazeTimer);
    gazeTimer = 0;
    gazeSeen = false;
    return;
  }
  if (gazeSeen || gazeTimer) return;
  gazeTimer = window.setTimeout(() => {
    gazeTimer = 0;
    gazeSeen = true;
    emit("gaze");
  }, 3000);
}

function onPointerLeave() {
  window.clearTimeout(gazeTimer);
  gazeTimer = 0;
  gazeSeen = false;
}

function setBlink(value) {
  if (!controller) return;
  if (value === null) {
    // 先归零再交还自动眨眼；只清 override 会留下 blink=1，眼睛再也睁不开
    controller.setParam("blink", 0);
    controller.clearOverrides("blink");
    // 刚手动眨过就先不开自动眨眼，否则两下会连在一起
    controller.setAutoBlink(performance.now() >= blinkHoldUntil);
    return;
  }
  controller.setParam("blink", value);
  controller.setAutoBlink(false);
}

// 情绪 → 表情帧：进入用高阈值、退出用低阈值，免得在边上闪
const MOOD_FACES = [
  { key: "surprise", enter: 45, exit: 20, frame: 3 },
  { key: "anger", enter: 50, exit: 30, frame: 1 },
  { key: "shy", enter: 30, exit: 18, frame: 5 },
  { key: "sorrow", enter: 25, exit: 15, frame: 2 },
  { key: "joy", enter: 20, exit: 12, frame: 0 },
];

// 表情帧之外再叠一点身体语言，参数名都对得上 params.ts 里的那几套预设
const MOOD_TONE = {
  joy: { eyeSmile: 0.7, starry: 0.35, browRaise: 0.45, browAngle: 0.22, mouthForm: 1 },
  sorrow: { browAngle: 0.55, browRaise: 0.3, headPitch: -4 },
  shy: { eyeSmile: 0.3, headPitch: -3 },
  surprise: { eyeWide: 0.6 },
  anger: { browAngle: -0.55, mouthForm: -0.4 },
};
const TONE_KEYS = ["eyeSmile", "eyeWide", "starry", "browRaise", "browAngle", "mouthForm", "headPitch"];
// 临场小表情用的帧（frame 0 是平静帧，喜靠次级参数做）
const FLASH_FRAMES = { joy: 0, anger: 1, sorrow: 2, surprise: 3, shy: 5 };

function pickMood() {
  const mood = props.mood || {};
  const value = (key) => Number(mood[key] ?? 0);
  // 先看有没有更强的情绪正在进入：优先级高的可以立刻压掉当前这张脸
  for (const item of MOOD_FACES) {
    if (value(item.key) >= item.enter) {
      activeMood = item.key;
      return item;
    }
  }
  // 没有新情绪进来，当前这张只要还没跌出退出线就继续挂着
  const current = MOOD_FACES.find((item) => item.key === activeMood);
  if (current && value(current.key) >= current.exit) return current;
  activeMood = "";
  return null;
}

function setExpression(frame, tone) {
  controller.setParam("exprIndex", frame);
  for (const key of TONE_KEYS) controller.clearOverrides(key);
  if (!tone) return;
  for (const [key, value] of Object.entries(tone)) controller.setParam(key, value);
}

function applyFace() {
  if (!controller) return;
  if (flash && performance.now() >= flash.until) flash = null;
  // 睡着只管闭眼：疲惫从 95 掉到 30 的整场觉里都是闭着的，不会掉到 85 以下就变成“困”
  const deep = props.sleeping || props.fatigue >= DEEP;
  // 长睡不演临场小表情，但怒/惊本来就能越过闭眼，别把它们一起吞掉
  if (flash && deep && flash.key !== "anger" && flash.key !== "surprise") flash = null;
  // 怒/惊一上来，害羞这类临场小表情当场让位，别两张脸打架
  const mood = props.mood || {};
  if (flash && flash.key !== "anger" && flash.key !== "surprise") {
    if (Number(mood.anger ?? 0) >= 50 || Number(mood.surprise ?? 0) >= 45) flash = null;
  }
  const picked = flash
    ? { key: flash.key, frame: FLASH_FRAMES[flash.key] }
    : pickMood();
  if (picked && picked.key === "anger") {
    // 恼怒期间由表情帧接管，敲击的临时闭眼让位
    pulse = null;
    window.clearTimeout(pulseTimer);
  }
  if (pulse && performance.now() >= pulse.until) pulse = null;
  if (pulse) {
    setBlink(pulse.closed ? 1 : 0);
    return;
  }

  const tired = !deep && props.fatigue >= TIRED;
  let frame = 0;
  let tone = null;
  if (picked) {
    const key = picked.key;
    const strong = key === "surprise" || key === "anger";
    if (strong || (!deep && (key === "shy" || (!tired && (key === "sorrow" || key === "joy"))))) {
      frame = picked.frame;
      tone = MOOD_TONE[key] || null;
    }
  }
  if (!picked || !tone) {
    if (tired) frame = 4;
    else if (deep) frame = 0;
  }
  setExpression(frame, tone);
  faceIndex.value = frame;
  // 闭眼走 alpha 交叉：表情整帧在 blink 0.2–0.5 让位给 eye_closed_*，
  // 这里只决定“该不该一直闭着”，不压任何图层的形状
  const eyed = frame !== 0 && frame !== 4;
  setBlink(deep && !eyed ? 1 : null);
}

// 临场小表情（例如被盯着看时羞一下），不写后台、只演几秒
function react(key, ms = 2600) {
  if (!(key in FLASH_FRAMES)) return;
  const mood = props.mood || {};
  // 硬情绪正占着就不抢戏：恼着的时候不会因为被看就变害羞
  if (key === "shy" && (Number(mood.anger ?? 0) >= 50 || Number(mood.surprise ?? 0) >= 45)) return;
  if (key === "joy" && Number(mood.sorrow ?? 0) >= 40) return;
  flash = { key, until: performance.now() + ms };
  applyFace();
  clearTimeout(flashTimer);
  flashTimer = window.setTimeout(() => {
    flash = null;
    applyFace();
  }, ms + 16);
}

// 重播一次显形：纹理不重传，只让聚拢金粒和淡入从头再来（兽转人用它接力）
async function replay() {
  if (!controller) return;
  ready.value = false;
  hardHide.value = true;
  loadMotes = [];
  loadUntil = 0;
  await nextFrame();
  hardHide.value = false;
  await nextFrame();
  if (controller) ready.value = true;
}

function nextFrame() {
  return new Promise((resolve) => {
    requestAnimationFrame(() => requestAnimationFrame(resolve));
  });
}

// 醒着敲：闭一下眼；长睡不眨眼，交给怒/惊表情
function knockPulse() {
  if (props.sleeping || props.fatigue >= DEEP) return;
  pulse = { closed: true, until: performance.now() + 150 };
  applyFace();
  clearTimeout(pulseTimer);
  pulseTimer = window.setTimeout(() => {
    pulse = null;
    blinkHoldUntil = performance.now() + 1600 + Math.random() * 800;
    applyFace();
    clearTimeout(blinkHoldTimer);
    blinkHoldTimer = window.setTimeout(() => applyFace(), blinkHoldUntil - performance.now() + 20);
  }, 166);
}

watch(
  () => props.fatigue,
  () => applyFace()
);
watch(
  () => props.sleeping,
  () => applyFace()
);
watch(
  () => props.mood,
  () => applyFace(),
  { deep: true }
);

onMounted(async () => {
  const startedAt = performance.now();
  layout();
  window.addEventListener("resize", layout);
  document.addEventListener("visibilitychange", onVisibility);
  // 首帧尺寸可能是 0（外层还没排好），尺寸一稳定就重新量，金粒才有地方绕
  if (window.ResizeObserver && stage.value) {
    stageObserver = new ResizeObserver(() => layout());
    stageObserver.observe(stage.value);
  }
  if (sparkCtx) {
    sparkLast = performance.now();
    sparkRaf = requestAnimationFrame(stepSparks);
  }
  // 先把页面和金粒放上屏，再碰 WebGL：82 层纹理解码/上传会按住合成器，
  // 和首屏抢同一帧的结果就是「卡一下页面才出现」
  await new Promise((resolve) => {
    window.setTimeout(resolve, 180);
  });
  controller = new AvatarController({
    canvas: canvas.value,
    manifest: AVATAR5_MANIFEST,
    sources: AVATAR5_SOURCES,
    autoStart: true,
  });
  // 放大后视线位移按倍率反算，眼睛不会随缩放乱跑
  controller.setGazeZoomCompensate(true);
  applyZoom();
  try {
    await controller.mount();
    // 调好的默认造型：基底参数 + 63 层覆盖，缺一份就走样
    if (controller) controller.applyPreset(presetFile.list[0]);
    // 视线中心：预设里带了就用，没带沿用画布正中（0.5 / 0.5）
    const center = presetFile.gazeCenter || presetFile.list[0].gazeCenter;
    if (controller && center && Number.isFinite(Number(center.x)) && Number.isFinite(Number(center.y))) {
      controller.setGazeCenter(Number(center.x), Number(center.y));
    }
    watch(
      ready,
      (value) => {
        if (!value) return;
        // 金粒退场的闸门挂在“人形真的淡入完成”上，而不是定时器：
        // 画布 opacity 过渡结束（或最迟 2.6 秒兜底）之后，金粒才开始散
        let released = false;
        const release = () => {
          if (released) return;
          released = true;
          loadUntil = performance.now() + 3000;
        };
        const el = canvas.value;
        if (!el) {
          release();
          return;
        }
        el.addEventListener("transitionend", release, { once: true });
        window.setTimeout(release, 2600);
      },
      { immediate: true }
    );
    applyFace();
    // 素材已经全部进显存：通知启动遮罩可以收了（接下来金粒继续收拢属于显形，不是加载）
    window.dispatchEvent(new Event("miluan:figure-ready"));
    // 显形要看得见：金粒至少聚拢 6 秒，加载没透就别急着让她出来
    const remain = 6000 - (performance.now() - startedAt);
    if (remain > 0) {
      await new Promise((resolve) => {
        window.setTimeout(resolve, remain);
      });
    }
    await nextFrame();
    if (controller) ready.value = true;
    // 兽形下这层是透明的，没必要每帧还画 82 层，白烧 GPU
    if (controller && !props.interactive) controller.stop();
  } catch (err) {
    console.warn("[figure] 人形初始化失败", err);
  }
});

// 显形 / 收起时开关渲染循环：看不见的时候一帧都不画
watch(
  () => props.interactive,
  (value) => {
    if (!controller) return;
    if (value) controller.start();
    else controller.stop();
  }
);

// 切标签 / 最小化回来：短暂离开只恢复渲染；离开久了重播一次显形，用金粒盖住重新合成那几帧
let hiddenAt = 0;
function onVisibility() {
  if (document.hidden) {
    hiddenAt = performance.now();
    controller?.stop();
    return;
  }
  const away = hiddenAt ? performance.now() - hiddenAt : 0;
  hiddenAt = 0;
  if (!controller || !props.interactive) return;
  controller.start();
  if (away > 8000) replay();
}

onBeforeUnmount(() => {
  document.removeEventListener("visibilitychange", onVisibility);
  window.removeEventListener("resize", layout);
  stageObserver?.disconnect();
  stageObserver = null;
  window.clearTimeout(pulseTimer);
  window.clearTimeout(blinkHoldTimer);
  window.clearTimeout(gazeTimer);
  window.clearTimeout(flashTimer);
  cancelAnimationFrame(zoomRaf);
  cancelAnimationFrame(sparkRaf);
  sparks = [];
  controller?.destroy();
  controller = null;
});
</script>

<template>
  <div
    ref="stage"
    class="figure-stage"
    :data-face="faceIndex"
    @wheel="onWheel"
    @pointermove="onPointerMove"
    @pointerleave="onPointerLeave"
  >
    <div ref="core" class="figure-core">
      <div ref="zoomHost" class="figure-zoom">
        <canvas
          ref="canvas"
          :class="{ ready, 'hard-hide': hardHide }"
          @click="onClick"
        ></canvas>
      </div>
    </div>
    <canvas ref="spark" class="figure-spark"></canvas>
    <canvas ref="sparkTop" class="figure-spark figure-spark-top"></canvas>
  </div>
</template>

<style scoped>
.figure-stage {
  position: absolute;
  inset: 0;
  overflow: hidden;
}
.figure-core {
  position: absolute;
  left: 50%;
  top: 50%;
  transform: translate(-50%, -50%);
  /* 人偶压在金尘之上：金粒在身后当氛围，不盖脸 */
  z-index: 1;
}
.figure-zoom {
  position: relative;
  width: 100%;
  height: 100%;
  transform-origin: 50% 50%;
  will-change: transform;
}
.figure-zoom canvas {
  display: block;
  width: 100%;
  height: 100%;
  opacity: 0;
  /* 只淡不模糊：整块画布做 filter 过渡会每帧重算高斯模糊，加载完必卡一下 */
  transition: opacity 1.6s ease;
  will-change: opacity;
}
.figure-zoom canvas.ready {
  opacity: 1;
}
.figure-zoom canvas.hard-hide {
  opacity: 0;
  transition: none;
}
.figure-spark {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  pointer-events: none;
  z-index: 0;
}
/* 只有敲头迸出的火花走这一层，压在人偶上面 */
.figure-spark-top {
  z-index: 3;
}
</style>
