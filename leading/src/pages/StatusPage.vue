<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { api } from "../lib/api";
import { depthLabel, stepLabel } from "../lib/format";
import Lifeform from "../components/Lifeform.vue";
import FigureForm from "../components/FigureForm.vue";

const props = defineProps({
  ambient: { type: Boolean, default: false },
  interactive: { type: Boolean, default: true },
});

const status = ref(null);
const error = ref("");
const busy = ref(false);
const doorBusy = ref(false);
const doorNote = ref("");
const specialtyBusy = ref(false);
// 附言平时只留一枚小字，点开才出一条下划线，别在角落摆个空框子
const noteOpen = ref(false);
const noteInput = ref(null);
const knockBusy = ref(false);
const knockLine = ref("");
// 形态：默认人形，右下角小字换兽形；记在本地，翻页回来不跳
// 一律以图腾开场：人形一挂载就要传 82 层纹理，不能让它拖首屏
const form = ref("兽");
const formNote = ref("");
// 人形一进页面就开始挂载：加载过程由金粒环盖着，等它真加载完动画才退
const humanMounted = ref(true);
watch(form, (value) => {
  if (value === "人") humanMounted.value = true;
});
const life = ref(null);
const figure = ref(null);
const lineIndex = ref(0);
const nowTs = ref(Date.now());
let timer = 0;
let lineTimer = 0;
let tickTimer = 0;
let formTimer = 0;
let knockLineTimer = 0;
// 点头部的三下：5 秒窗口，只存时间戳
let knockTaps = [];
// 兽形连点的三下：同样 5 秒口径，用来接力成人形
let lifeTaps = [];

const progress = computed(() => status.value?.progress || {});
const state = computed(() => progress.value.state || "OFFLINE");
const round = computed(() => progress.value.round || 0);
// 轮次最多三位：满一千就回零，千位在左下角记成 1+、2+
const roundShown = computed(() => String(round.value % 1000).padStart(2, "0"));
const roundMilestone = computed(() => Math.floor(round.value / 1000));
// 真实数值只来自后端 stats.status，别再读不存在的 energy/hunger/intimacy
const bodyStats = computed(() => status.value?.stats?.status || {});
const fatigue = computed(() => Number(bodyStats.value.fatigue ?? 0));
const focus = computed(() => Number(bodyStats.value.focus ?? 0));
// 开放：低于 50 时兽形不给变人，免得她想藏的时候被拽出来
const openness = computed(() => Number(status.value?.stats?.personality?.openness ?? 0));
// 后台情绪只喂人形表情，不在页面上读数
const mood = computed(() => status.value?.stats?.mood || {});
// 最近一条情绪事件：8 秒内到就当场闪一下，让聊天里的判断在望气页看得见
const moodReaction = computed(() => status.value?.stats?.mood_reaction || null);
let lastReactionTs = "";
watch(moodReaction, (value) => {
  if (!value || form.value !== "人" || !value.ts) return;
  // 敲击只给闭眼和金粒，不再额外闪一张脸；脸色由情绪值过阈值决定
  if (value.kind === "knock") return;
  if (value.ts === lastReactionTs) return;
  lastReactionTs = value.ts;
  const age = Date.now() - new Date(value.ts).getTime();
  if (!Number.isFinite(age) || age > 8000) return;
  figure.value?.react(value.key, 3200);
});
const vitals = computed(() => {
  const body = bodyStats.value;
  const pantry = Number(status.value?.stats?.pantry ?? 0);
  return [
    { id: "satiety", k: "饱腹", en: "SATIETY", val: Number(body.satiety ?? 0), max: 100 },
    { id: "fatigue", k: "疲惫", en: "FATIGUE", val: Number(body.fatigue ?? 0), max: 100 },
    { id: "focus", k: "专注", en: "FOCUS", val: Number(body.focus ?? 0), max: 100 },
    { id: "pantry", k: "粮仓", en: "PANTRY", val: pantry, max: 160 },
  ];
});

// 只有你亲手敲出来的那几点才浮字；后台轮次与时间衰减不打扰
const vitalFlash = ref({});
let vitalTimer = 0;
let vitalSeq = 0;

function flashVitals(changes) {
  const next = {};
  for (const [id, delta] of Object.entries(changes)) {
    if (delta) next[id] = { delta, key: (vitalSeq += 1) };
  }
  if (!Object.keys(next).length) return;
  vitalFlash.value = next;
  window.clearTimeout(vitalTimer);
  vitalTimer = window.setTimeout(() => {
    vitalFlash.value = {};
  }, 1300);
}

// 敲一笔的三围成本是固定的疲惫 +1、专注 −1；已经顶格或见底就不虚报
function flashKnockVitals() {
  flashVitals({
    fatigue: fatigue.value >= 100 ? 0 : 1,
    focus: focus.value <= 0 ? 0 : -1,
  });
}

// 角落只放一行：整句话先压平空白，再在标点处收尾，别把半句晾在那儿
function clip(text, limit = 20) {
  const value = String(text || "").replace(/\s+/g, " ").trim();
  if (value.length <= limit) return value;
  const head = value.slice(0, limit);
  for (const mark of ["。", "！", "？", "…"]) {
    const cut = head.lastIndexOf(mark);
    if (cut >= 6) return head.slice(0, cut + 1);
  }
  for (const mark of ["，", "、", "；", "："]) {
    const cut = head.lastIndexOf(mark);
    if (cut >= 8) return head.slice(0, cut);
  }
  return `${head}…`;
}

const line = computed(() => {
  const mono = status.value?.activity?.decision?.inner_monologue;
  const events = progress.value.events || [];
  // 敲门的记录只属于敲击自己那一行，别再混进她的话里
  const labels = events
    .filter((item) => item.kind !== "knock" && item.label)
    .slice(-6)
    .reverse()
    .map((item) => item.label);
  if (!labels.length) return clip(mono) || "尚无痕迹";
  return clip(labels[lineIndex.value % labels.length]);
});

const stateWord = computed(() => ({
  SLEEPING: "沉睡",
  BUSY: "觅食中",
  IDLE: "醒着",
  OFFLINE: "离线",
}[state.value] || state.value));

const curiosity = computed(() => status.value?.curiosity || null);
const queries = computed(() =>
  (curiosity.value?.interests || []).map((item) => item.query).filter(Boolean)
);

const schedule = computed(() => status.value?.schedule || {});
// 自我学习的两相：全相（各域都看）↔ 定相（自定专向：代码 · AI · 计算机）
const specialty = computed(() => status.value?.specialty || {
  active: false,
  word: "全相",
  special_word: "定相",
  domain: "代码 · AI · 计算机",
});

async function toggleSpecialty() {
  if (specialtyBusy.value) return;
  specialtyBusy.value = true;
  error.value = "";
  try {
    await api.setSpecialty(!specialty.value.active);
    await refresh();
  } catch (err) {
    error.value = err.message || String(err);
  } finally {
    specialtyBusy.value = false;
  }
}
const activityNow = computed(() => status.value?.activity || null);
const decision = computed(() => activityNow.value?.decision || {});

// 倒计时前端自己走，别每秒打一次接口
const secondsLeft = computed(() => {
  const target = new Date(schedule.value.next_wake_ts || "").getTime();
  if (!Number.isFinite(target)) return null;
  return Math.max(0, Math.round((target - nowTs.value) / 1000));
});

function clockText(seconds) {
  if (seconds == null) return "—";
  const minutes = Math.floor(seconds / 60);
  const rest = Math.round(seconds % 60);
  return `${String(minutes).padStart(2, "0")}:${String(rest).padStart(2, "0")}`;
}

function hmsText(seconds) {
  const total = Math.max(0, Math.round(seconds));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const rest = total % 60;
  return [hours, minutes, rest].map((value) => String(value).padStart(2, "0")).join(":");
}

const nextText = computed(() => {
  if (state.value === "BUSY") return "正在跑这一轮";
  if (secondsLeft.value == null) return "未排期";
  if (secondsLeft.value <= 0) return "随时可以醒";
  // 睡多久都可能，统一按时:分:秒走，别在小时和分秒之间换单位
  return `下次 ${hmsText(secondsLeft.value)}`;
});

const currentStep = computed(() => progress.value.current_step || "");
const stepTotal = computed(() => Number(progress.value.step_total || 0));
// 每轮要走的步骤是按状态现挑的，序号和总数都不固定，所以只显示“现在在做什么”
const busyText = computed(() => {
  if (currentStep.value) return stepLabel(currentStep.value);
  if (!stepTotal.value) return "正在决定这一轮做什么…";
  const last = progress.value.last_step;
  return last ? `${stepLabel(last)}…` : "正在跑这一轮…";
});
const stepClock = computed(() => {
  const started = new Date(progress.value.step_started_ts || "").getTime();
  if (!Number.isFinite(started)) return "";
  return clockText(Math.max(0, Math.round((nowTs.value - started) / 1000)));
});

// “搜什么得到什么”：取本轮觅食步骤里每个问题命中的条数
const queryHits = computed(() => {
  const steps = activityNow.value?.steps || [];
  for (let index = steps.length - 1; index >= 0; index -= 1) {
    const item = steps[index];
    if (item?.name === "forage" && Array.isArray(item?.data?.queries)) {
      return item.data.queries;
    }
  }
  return [];
});

const decisionLine = computed(() => {
  const value = decision.value;
  if (!value || value.should_forage === undefined) return "";
  return [
    value.should_forage ? `觅食 · ${depthLabel(value.forage_depth)}` : "不觅食",
    value.should_compile ? "编译" : "不编译",
    value.should_reflect ? "反思" : "不反思",
  ].join(" / ");
});

const stepLine = computed(() => {
  if (state.value === "BUSY") {
    return stepTotal.value ? "正在跑这一轮…" : "正在决定这一轮做什么…";
  }
  return decisionLine.value || "等下一次唤醒";
});

async function refresh() {
  try {
    const [snapshot] = await Promise.all([api.status()]);
    status.value = snapshot;
    nowTs.value = Date.now();
    error.value = "";
  } catch (err) {
    error.value = err.message || String(err);
    status.value = null;
  }
}

async function runOnce() {
  if (busy.value || state.value === "BUSY") return;
  busy.value = true;
  error.value = "";
  try {
    await api.run();
    life.value?.burst(1.4);
    setTimeout(refresh, 1200);
  } catch (err) {
    error.value = err.message || String(err);
  } finally {
    busy.value = false;
  }
}

// 门禁：先留一句附言（可不写），确认后才真正启上
function openDoor() {
  if (doorBusy.value) return;
  if (schedule.value.door_locked) {
    setDoor(false);
    return;
  }
  doorNote.value = "";
  noteOpen.value = true;
  nextTick(() => noteInput.value?.focus());
}

function cancelDoor() {
  noteOpen.value = false;
  doorNote.value = "";
}

function confirmDoor() {
  if (noteOpen.value) setDoor(true);
}

async function setDoor(lock) {
  if (doorBusy.value) return;
  doorBusy.value = true;
  error.value = "";
  try {
    await api.setDoor(lock, doorNote.value.trim());
    doorNote.value = "";
    noteOpen.value = false;
    await refresh();
  } catch (err) {
    error.value = err.message || String(err);
  } finally {
    doorBusy.value = false;
  }
}

// 兽形图腾下的「敲一下」：睡着才应声，醒着按钮是禁用的
async function knockOnce() {
  if (knockBusy.value) return;
  knockBusy.value = true;
  error.value = "";
  knockLine.value = "";
  try {
    const result = await api.knock();
    knockLine.value = clip(result?.line, 16);
    if (result?.ok) {
      flashKnockVitals();
      // 长睡（≥85）被敲一下就恼：回话这一刻后台已经记了怒，不必等下一次轮询
      if (fatigue.value >= 85) figure.value?.react("anger", 5000);
    }
    // 应一句就够，过一会儿收掉，别在角落留一句过期的话
    window.clearTimeout(knockLineTimer);
    knockLineTimer = window.setTimeout(() => {
      knockLine.value = "";
    }, 12000);
    await refresh();
  } catch (err) {
    // 十分钟冷却里再敲她不会重复应声，这不算页面要报的错
    const message = err.message || String(err);
    if (!message.includes("秒后再来")) error.value = message;
  } finally {
    knockBusy.value = false;
  }
}

function toggleForm() {
  form.value = form.value === "人" ? "兽" : "人";
  localStorage.setItem("miluan_form", form.value);
  formNote.value = form.value === "人" ? "人形" : "兽形";
  window.clearTimeout(formTimer);
  formTimer = window.setTimeout(() => {
    formNote.value = "";
  }, 1800);
  // 换成人形重播一次显形；换成兽形让图腾先炸开再聚回来，两边都不硬切
  if (form.value === "人") nextTick(() => figure.value?.replay());
  else nextTick(() => life.value?.burst(1.2));
}

// 点头部：睡着时第一下叫醒；醒着 5 秒内连敲三下才记一笔；只是小憩时连敲三下也会恼
function onFigureKnock() {
  if (schedule.value.running) return;
  const now = Date.now();
  while (knockTaps.length && now - knockTaps[0] > 5000) knockTaps.shift();
  knockTaps.push(now);
  const count = knockTaps.length;
  if (count >= 3) knockTaps.length = 0;
  if (schedule.value.sleeping) {
    // 长睡那一下已经在叫醒时记过怒；疲惫 <85 的小憩被连敲三下同样会恼
    if (count === 1) knockOnce();
    else if (count >= 3 && fatigue.value < 85) tapAwake();
    return;
  }
  if (count >= 3) tapAwake();
}

// 兽形连点三下：炸开的粒子直接接成人形的显形金粒；开放不足 50 就不给她出来
function onLifeTap() {
  if (!props.interactive || form.value !== "兽") return;
  const now = Date.now();
  while (lifeTaps.length && now - lifeTaps[0] > 5000) lifeTaps.shift();
  lifeTaps.push(now);
  if (lifeTaps.length < 3) return;
  lifeTaps.length = 0;
  if (openness.value < 50) {
    formNote.value = `开放 ${openness.value} · 还不想出来`;
    window.clearTimeout(formTimer);
    formTimer = window.setTimeout(() => {
      formNote.value = "";
    }, 2000);
    return;
  }
  life.value?.burst(1.9);
  // 炸开的半径就在人形金粒起步的那一圈上，隔一拍就收，接成同一段显形
  window.setTimeout(() => {
    form.value = "人";
    localStorage.setItem("miluan_form", "人");
    nextTick(() => figure.value?.replay());
  }, 120);
}

// 鼠标在她身上停满 3 秒：当场羞一下，后台十分钟才记一次
async function onFigureGaze() {
  figure.value?.react("shy", 2600);
  const last = Number(localStorage.getItem("miluan_gaze_ts") || 0);
  if (Date.now() - last < 600000) return;
  localStorage.setItem("miluan_gaze_ts", String(Date.now()));
  try {
    await api.gaze();
  } catch {}
}

async function tapAwake() {
  // 三下必然记一笔怒，当场换脸，不等接口和轮询回来
  figure.value?.react("anger", 5000);
  try {
    await api.knock(true);
    flashKnockVitals();
    await refresh();
  } catch (err) {
    error.value = err.message || String(err);
  }
}

onMounted(async () => {
  await refresh();
  timer = window.setInterval(refresh, 4000);
  lineTimer = window.setInterval(() => {
    lineIndex.value += 1;
  }, 6000);
  tickTimer = window.setInterval(() => {
    nowTs.value = Date.now();
  }, 1000);
});

onBeforeUnmount(() => {
  window.clearInterval(timer);
  window.clearInterval(lineTimer);
  window.clearInterval(tickTimer);
  window.clearTimeout(formTimer);
  window.clearTimeout(knockLineTimer);
  window.clearTimeout(vitalTimer);
});
</script>

<template>
  <section class="scene" :class="{ ambient }">
    <!-- 两副显形都常驻：切换只换透明度，兽转人不再重传 82 层纹理 -->
    <!-- 人形挂过一次就留着；首次显形时才创建，兽形下不为它付加载代价 -->
    <div v-if="humanMounted" class="scene-figure scene-figure-human" :class="{ 'is-hidden': form !== '人' }">
      <FigureForm
        ref="figure"
        :fatigue="fatigue"
        :sleeping="Boolean(schedule.sleeping)"
        :mood="mood"
        :interactive="interactive && form === '人'"
        @knock="onFigureKnock"
        @gaze="onFigureGaze"
      />
    </div>
    <div class="scene-figure scene-figure-beast" :class="{ 'is-hidden': form !== '兽' }">
      <Lifeform
        ref="life"
        :state="state"
        :round="round"
        :active="form === '兽'"
        :interactive="interactive && form === '兽'"
        @tap="onLifeTap"
      />
    </div>

    <div class="scene-ui">
      <div class="corner-block tl">
        <span class="micro">自主觅食体</span>
        <h2 class="scene-name">麋鸹</h2>
        <span class="micro dim">四不像 · 独脉 · <button
          type="button"
          class="scene-specialty"
          :class="{ on: specialty.active }"
          :disabled="specialtyBusy"
          :aria-pressed="specialty.active"
          :title="specialty.active ? `定相：自定专向 ${specialty.domain}，点击回全相` : `全相：各域都看，点击切到自设专向 ${specialty.domain}`"
          @click="toggleSpecialty"
        >{{ specialty.word }}</button></span>
      </div>

      <div class="corner-block tr">
        <span class="micro">轮次</span>
        <div class="scene-round-wrap">
          <transition name="num" mode="out-in">
            <div class="scene-round" :key="round">{{ roundShown }}</div>
          </transition>
          <span v-if="roundMilestone" class="scene-round-more">{{ roundMilestone }}+</span>
        </div>
        <span class="scene-state" :data-state="state"><i></i>{{ stateWord }}</span>
        <!-- 离线就是没排期：把“未排期 / 今日 0 轮”整块让给上面那句离线，不留空指标 -->
        <div v-if="state !== 'OFFLINE'" class="scene-clock">
          <b>{{ nextText }}</b>
          <span>
            今日 {{ schedule.today_rounds ?? 0 }} 轮
            <template v-if="schedule.door_locked"> · 门禁中</template>
            <template v-else-if="schedule.has_work && schedule.auto"> · 自动</template>
            <template v-else> · 睡着</template>
          </span>
        </div>
        <div class="scene-doors">
          <div v-if="noteOpen" class="scene-note-row">
            <input
              ref="noteInput"
              v-model="doorNote"
              class="scene-door-note"
              type="text"
              maxlength="60"
              placeholder="留句话，可不写"
              autocomplete="off"
              @keyup.enter="confirmDoor"
              @keyup.esc="cancelDoor"
            />
            <button class="scene-note-open" @click="cancelDoor">算了</button>
            <button class="scene-door" :disabled="doorBusy" @click="confirmDoor">启用</button>
          </div>
          <button
            v-else
            class="scene-door"
            :class="{ off: schedule.door_locked }"
            :disabled="doorBusy"
            @click="openDoor"
          >{{ schedule.door_locked ? "取消门禁" : "启用门禁" }}</button>
        </div>
      </div>

      <div class="corner-block bl">
        <div v-for="item in vitals" :key="item.k" class="vital">
          <span class="vital-k">{{ item.k }}<em>{{ item.en }}</em></span>
          <span class="vital-bar">
            <i :style="{ width: Math.max(0, Math.min(100, item.val / item.max * 100)) + '%' }"></i>
          </span>
          <span class="vital-v">
            {{ Math.round(item.val) }}
            <em
              v-if="vitalFlash[item.id]"
              :key="vitalFlash[item.id].key"
              class="vital-float"
            >{{ vitalFlash[item.id].delta > 0 ? "+" : "−" }}{{ Math.abs(vitalFlash[item.id].delta) }}</em>
          </span>
        </div>
        <div v-if="state === 'BUSY'" class="scene-step is-running">
          <span class="step-now"><i class="step-live-dot"></i>{{ busyText }}</span>
          <span class="step-bar"><i></i></span>
          <em>{{ stepClock }}</em>
        </div>
        <div v-else class="scene-step idle">
          <span class="step-now">{{ stepLine }}</span>
        </div>
      </div>

      <div class="corner-block br">
        <div v-if="curiosity" class="scene-curio">
          <span class="micro">正在想</span>
          <p class="curio-thought">{{ curiosity.thought || "还没有特别想追的。" }}</p>
        </div>
        <transition name="linefade" mode="out-in">
          <p class="scene-line" :key="lineIndex + line">{{ line }}</p>
        </transition>
        <p v-if="knockLine" class="scene-knock">{{ knockLine }}</p>
        <div class="scene-run-row">
          <button
            v-if="form === '人'"
            class="scene-form-btn"
            title="切成兽形图腾"
            @click="toggleForm"
          >换·兽形</button>
          <button
            v-if="form === '兽'"
            class="scene-knock-btn"
            :disabled="knockBusy || schedule.running || !schedule.sleeping"
            :title="schedule.running || !schedule.sleeping ? '她醒着，敲了也不应' : '叫醒她回一句'"
            @click="knockOnce"
          >{{ knockBusy ? "敲…" : "敲一下" }}</button>
          <button
            class="scene-run"
            data-cursor="推进"
            :disabled="busy || state === 'BUSY'"
            @click="runOnce"
          >{{ busy ? "唤醒中" : "推进一轮" }} <span>↗</span></button>
        </div>
      </div>

      <div v-if="queryHits.length" class="scene-hint">
        <span>这轮找</span><i></i>
        <span class="hint-query">{{ queryHits.slice(0, 3).map((item) => `${item.query} → ${item.count} 条`).join(" ／ ") }}</span>
      </div>
      <div v-else class="scene-hint">
        <span>{{ state === "BUSY" ? "正在觅食" : "睡着" }}</span><i></i>
        <span>{{ decisionLine || (queries.length ? queries.slice(0, 2).join(" / ") : "等下一次唤醒") }}</span>
      </div>
      <transition name="linefade">
        <p v-if="formNote" class="scene-form">{{ formNote }}</p>
      </transition>
      <p v-if="error" class="scene-error">{{ error }}</p>
    </div>
  </section>
</template>
