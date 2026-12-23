<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from "vue";

import LearnedList from "../components/LearnedList.vue";
import PageHead from "../components/PageHead.vue";
import RoundTimeline from "../components/RoundTimeline.vue";
import { api } from "../lib/api";
import { elapsedText, padRound, shortStamp, statusLabel } from "../lib/format";
import { useSweep } from "../lib/sweep";

const payload = ref(null);
const offline = ref(false);
const selectedRound = ref(0);
const longOpen = ref(false);
const hasLoaded = ref(false);
let timer = 0;

// 加载 = 倒带落格（useSweep）：首次取数前 sweeping=true，数据到达后扫完一趟再落定；后续 8s 轮询不再触发骨架
const { sweeping, start, finishCycle, onIteration } = useSweep(1200);

const rounds = computed(() => payload.value?.short_term?.rounds || []);
const ordered = computed(() => [...rounds.value].reverse());
const current = computed(() => payload.value?.current || null);
const selected = computed(
  () =>
    rounds.value.find((item) => item.round === selectedRound.value) ||
    current.value ||
    rounds.value[0] ||
    null,
);
const playing = computed(() => selected.value?.status === "running");
const longTerm = computed(() => payload.value?.long_term || { available: false, data: {} });
const wikiPages = computed(() => payload.value?.wiki_pages || 0);
const ghostSlots = Array.from({ length: 10 }, (_, i) => i + 1);
// 她信下来的说法都在这：一条一句，带来源；改口也在这里递
const facts = computed(() => {
  const rows = longTerm.value.data?.facts;
  return Array.isArray(rows) ? [...rows].reverse() : [];
});
const backlogCount = computed(() => {
  const rows = longTerm.value.data?.compile_backlog;
  return Array.isArray(rows) ? rows.length : 0;
});
// 她真正沉淀下来的结论：只有陈述、类型、重要度和稳固度；不挂原话和风化状态
const innerItems = computed(() => {
  const rows = longTerm.value.data?.items;
  return Array.isArray(rows) ? rows : [];
});
const kindLabels = {
  self: "关于自己",
  relation: "关于我们",
  preference: "偏好",
  habit: "习惯",
  belief: "看法",
};
function kindLabel(kind) {
  return kindLabels[kind] || "结论";
}
const fixId = ref("");
const fixText = ref("");
const fixBusy = ref(false);
const fixMsg = ref("");

function openFix(fact) {
  fixId.value = fact?.answer_id || "";
  fixText.value = "";
  fixMsg.value = "";
}
function closeFix() {
  fixId.value = "";
  fixText.value = "";
}
async function submitFix(fact) {
  const text = fixText.value.trim();
  if (!text || fixBusy.value || !fact?.answer_id) return;
  fixBusy.value = true;
  fixMsg.value = "";
  try {
    await api.reviseAnswer(fact.answer_id, text);
    closeFix();
    fixMsg.value = "改口递进去了，等她判。";
    await refresh();
  } catch (err) {
    fixMsg.value = `没递进去：${err.message || err}`;
  } finally {
    fixBusy.value = false;
  }
}

async function refresh() {
  const first = !hasLoaded.value;
  if (first) start();
  try {
    payload.value = await api.memory(10);
    const list = payload.value.short_term?.rounds || [];
    const exists = list.some((item) => item.round === selectedRound.value);
    if (!exists) selectedRound.value = payload.value.current?.round || list[0]?.round || 0;
    offline.value = false;
  } catch (err) {
    offline.value = true;
  } finally {
    if (first) {
      hasLoaded.value = true;
      finishCycle();
    }
  }
}

function onKeydown(event) {
  if (event.key === "Escape" && longOpen.value) longOpen.value = false;
}

onMounted(async () => {
  await refresh();
  timer = setInterval(refresh, 8000);
  window.addEventListener("keydown", onKeydown);
});

onBeforeUnmount(() => {
  clearInterval(timer);
  window.removeEventListener("keydown", onKeydown);
});
</script>

<template>
  <section class="page memory-page">
    <PageHead index="04" eyebrow="MEMORY / 旧简" title="旧简">
      <template #aside>
        <span class="chip">{{ rounds.length }} 轮在带</span>
        <button class="btn ghost" type="button" @click="longOpen = true">长期记忆</button>
        <button class="btn ghost" @click="refresh">刷新</button>
      </template>
    </PageHead>

    <div class="mem-body">
      <div class="tape-deck">
        <div class="reel" :class="{ spin: sweeping || playing }" aria-hidden="true"><i></i></div>
        <div class="tape-wrap">
          <div class="tape-caption">
            <span class="micro">SIDE A · 短期记忆</span>
            <span class="micro dim">{{ sweeping ? "正在倒带…" : "从左到右，越靠右越近 · 点一格回放" }}</span>
          </div>
          <div class="tape-rail" :class="{ writing: sweeping }">
            <template v-if="!payload">
              <div v-for="n in ghostSlots" :key="'g' + n" class="tape-cell ghost" aria-hidden="true">
                <span class="tape-no"></span>
                <i class="tape-wave"></i>
                <span class="tape-mark"></span>
              </div>
            </template>
            <button
              v-else
              v-for="(round, index) in ordered"
              :key="round.round"
              class="tape-cell real"
              :class="{
                active: round.round === selected?.round,
                dry: round.dry_run,
                off: round.status === 'failed',
              }"
              :style="{ '--i': index }"
              :disabled="sweeping"
              @click="selectedRound = round.round"
            >
              <span class="tape-no">{{ padRound(round.round) }}</span>
              <i class="tape-wave"></i>
              <span class="tape-mark">{{ round.learned.length }} 条</span>
            </button>
            <span v-if="sweeping" class="tape-head" @animationiteration="onIteration" aria-hidden="true"></span>
          </div>
        </div>
        <div class="reel" :class="{ spin: sweeping || playing }" aria-hidden="true"><i></i></div>
      </div>

      <div v-if="offline" class="empty-line mem-offline">她不在。</div>
      <div v-else-if="payload && !rounds.length" class="empty-line">带子还是空的，等她跑完一轮再来看。</div>

      <section v-if="selected" class="plate tape-detail" :class="{ resolved: !sweeping }">
        <div class="tape-top">
          <div class="tape-big">{{ padRound(selected.round) }}</div>
          <div class="tape-meta">
            <div class="tape-tags">
              <span class="badge" :class="selected.dry_run ? 'warn' : 'ok'">{{ selected.dry_run ? "演练轮次" : "正式轮次" }}</span>
              <span
                class="badge"
                :class="selected.status === 'failed' ? 'bad' : selected.status === 'running' ? 'warn' : 'ok'"
              >{{ statusLabel(selected.status) }}</span>
              <span class="badge">{{ selected.steps?.length || 0 }} 步 · {{ selected.learned?.length || 0 }} 条</span>
            </div>
            <p class="tape-span">
              {{ shortStamp(selected.started_ts) }} → {{ shortStamp(selected.ended_ts) }} ·
              {{ elapsedText(selected.started_ts, selected.ended_ts) }}
            </p>
          </div>
        </div>
        <p v-if="selected.decision?.inner_monologue" class="memory-monologue">"{{ selected.decision.inner_monologue }}"</p>
        <div class="tape-cols">
          <div class="tape-col">
            <h4 class="subhead">走完的步骤</h4>
            <RoundTimeline :steps="selected.steps || []" compact />
          </div>
          <div class="tape-col">
            <h4 class="subhead">带进来的候选</h4>
            <LearnedList :items="selected.learned || []" />
          </div>
        </div>
      </section>
    </div>

    <Teleport to="body">
      <Transition name="memory-drawer">
        <div
          v-if="longOpen"
          class="memory-drawer-mask"
          @click.self="longOpen = false"
        >
          <section class="memory-drawer" role="dialog" aria-modal="true" aria-label="长期记忆">
            <div class="memory-drawer-head">
              <div>
                <span class="micro">LONG-TERM / 长期记忆</span>
                <h3>长期记忆</h3>
              </div>
              <div class="memory-drawer-actions">
                <button class="memory-drawer-close" type="button" @click="longOpen = false">收起</button>
              </div>
            </div>
            <div v-if="longTerm.available" class="memory-facts">
              <div class="memory-inner">
                <span class="micro">INNER / 她沉淀下来的</span>
                <p v-if="!innerItems.length" class="empty-line">还没有哪段经历真正沉下来。</p>
                <ul v-else class="memory-item-list">
                  <li v-for="item in innerItems" :key="item.id" class="memory-item">
                    <p class="memory-item-text">{{ item.statement }}</p>
                    <p class="memory-item-meta">
                      <span>{{ kindLabel(item.kind) }}</span>
                      <span>重要 {{ item.importance }}</span>
                      <span>稳固 {{ item.stability_now ?? item.stability }}</span>
                      <span>{{ String(item.updated_ts || item.created_ts || "").slice(0, 10) }}</span>
                    </p>
                  </li>
                </ul>
              </div>
              <span class="micro">SAID / 据养育人说</span>
              <p v-if="!facts.length" class="empty-line">她还没认下你说过的事。</p>
              <ul v-else class="memory-fact-list">
                <li
                  v-for="(fact, i) in facts"
                  :key="fact.answer_id || `f${i}`"
                  class="memory-fact"
                >
                  <p v-if="fact.query" class="memory-fact-question">你问：{{ fact.query }}</p>
                  <p class="memory-fact-text">
                    <em class="memory-fact-src">{{ fact.source || "据养育人说" }}</em>{{ fact.text }}
                  </p>
                  <p class="memory-fact-meta">
                    <span>{{ fact.topic || "未归题" }}</span>
                    <span>{{ String(fact.ts || "").slice(0, 10) }}</span>
                    <button
                      v-if="fact.answer_id && fixId !== fact.answer_id"
                      type="button"
                      class="memory-fact-fix"
                      @click="openFix(fact)"
                    >改口</button>
                  </p>
                  <div v-if="fixId === fact.answer_id" class="memory-fact-form">
                    <textarea
                      v-model="fixText"
                      rows="2"
                      maxlength="200"
                      placeholder="说清上次哪里不对，两百字以内"
                      :disabled="fixBusy"
                    ></textarea>
                    <div class="memory-fact-foot">
                      <span class="memory-fact-count">{{ fixText.length }}/200</span>
                      <button
                        type="button"
                        class="memory-fact-fix is-on"
                        :disabled="fixBusy || !fixText.trim()"
                        @click="submitFix(fact)"
                      >{{ fixBusy ? "递…" : "递过去" }}</button>
                      <button type="button" class="memory-fact-fix" @click="closeFix">算了</button>
                    </div>
                  </div>
                </li>
              </ul>
              <p v-if="backlogCount" class="memory-fact-backlog">
                还有 {{ backlogCount }} 条太长，没进旧简，等着编进知识页。
              </p>
              <p v-if="fixMsg" class="memory-fact-msg">{{ fixMsg }}</p>
            </div>
            <div v-else class="empty-line">经验层还没凝成 · 知识库已有 {{ wikiPages }} 页</div>
          </section>
        </div>
      </Transition>
    </Teleport>
  </section>
</template>
