<script setup>
import { computed, ref } from "vue";

import { degradeTurns, visitsForTopic } from "../lib/traceLife";
import { clockStamp, dateStamp } from "../lib/trace";

const props = defineProps({
  item: { type: Object, default: null },
  visits: { type: Array, default: () => [] },
  notes: { type: Array, default: () => [] },
  now: { type: Number, default: () => Date.now() },
  inviting: { type: Boolean, default: false },
  inviteReply: { type: String, default: "" },
});

const emit = defineEmits(["save-note", "invite"]);

const DAY = 24 * 60 * 60 * 1000;
const LEVEL_NAME = ["暗点", "D1", "D2", "D3"];

const topic = computed(() => props.item?.topic || null);
const life = computed(() => props.item?.life || null);
const levelName = computed(() => LEVEL_NAME[life.value?.level || 0]);

const herVisits = computed(() => visitsForTopic(topic.value, props.visits));
const herNote = computed(() => {
  const rows = herVisits.value.filter((row) => String(row.note || "").trim());
  return rows.length ? rows[rows.length - 1].note : "";
});

const note = computed(
  () => (props.notes || []).find((row) => row.key === props.item?.key) || null,
);
const draft = ref("");

function save() {
  const text = draft.value.trim();
  if (!text || !props.item?.key) return;
  emit("save-note", {
    key: props.item.key,
    turn_ts: topic.value?.startTs || "",
    text,
  });
  draft.value = "";
}

function remove() {
  if (!props.item?.key) return;
  emit("save-note", {
    key: props.item.key,
    turn_ts: topic.value?.startTs || "",
    text: "",
  });
}

const days = computed(() => {
  const until = life.value?.brightUntil;
  if (!Number.isFinite(until)) return 0;
  return Math.max(0, Math.ceil((until - props.now) / DAY));
});

const stateText = computed(() => {
  const value = life.value;
  if (!value) return "";
  if (value.level === 3) return "永久亮着";
  if (value.state === "bright") return `还亮着 · 剩 ${days.value} 天`;
  if (value.state === "dim") return "已经暗了";
  return value.textMode === "full" ? `暗点 · 还能读 ${days.value} 天` : "暗点 · 只剩计数";
});

const canInvite = computed(
  () => (life.value?.level || 0) >= 2 && !String(herNote.value || "").trim(),
);
const herPercent = computed(() => Math.round((life.value?.keepRatio.her ?? 1) * 100));
const yourPercent = computed(() => Math.round((life.value?.keepRatio.keeper ?? 1) * 100));
const lookSeconds = computed(() => Math.max(5, (life.value?.rounds || 1) * 5));

// 降级正文由纯函数生成，同一段话每次渲染都一致。
const shown = computed(() => {
  const value = life.value;
  if (!topic.value || !value) return [];
  if (value.textMode === "degraded") {
    return degradeTurns(topic.value, value.keepRatio, topic.value.key);
  }
  return (topic.value.turns || []).filter((turn) => turn.hasUser || turn.reply);
});

const dateText = computed(() => dateStamp(topic.value?.start || 0));
const rangeText = computed(() => {
  const from = clockStamp(topic.value?.start || 0);
  const to = clockStamp(topic.value?.end || 0);
  const count = topic.value?.count || 0;
  return from === to ? `${count} 个来回` : `${from} — ${to} · ${count} 个来回`;
});
</script>

<template>
  <article
    v-if="life && topic"
    class="trace-read"
    :class="[`is-level-${life.level}`, `is-${life.state}`]"
  >
    <div class="trace-convo">
      <div class="trace-ticks" :class="{ 'is-dim': life.state !== 'bright' }" aria-hidden="true">
        <i v-for="n in Math.min(3, life.level)" :key="n"></i>
      </div>

      <div class="trace-copy">
        <p class="trace-title">{{ topic.title }}</p>
        <p class="trace-time">
          <span class="d">{{ dateText }}</span>
          <span class="sep">·</span>
          <span>{{ rangeText }}</span>
        </p>

        <p class="trace-life">
          <span class="trace-level" :class="`is-level-${life.level}`">{{ levelName }}</span>
          <span class="trace-life-state">{{ stateText }}</span>
          <span class="trace-life-count">{{ life.sentences }} 句 · {{ life.rounds }} 个来回</span>
          <span v-if="life.level === 3" class="trace-forever">留痕 · 永久</span>
        </p>

        <template v-if="life.textMode === 'counts'">
          <p class="trace-forgot">
            只记得说过 <b>{{ life.sentences }}</b> 句话、<b>{{ life.rounds }}</b> 个来回。
          </p>
        </template>
        <template v-else>
          <p v-if="life.textMode === 'degraded'" class="trace-degrade-note">
            她记得 {{ herPercent }}% · 你记得 {{ yourPercent }}%
          </p>
          <div v-for="turn in shown" :key="turn.key" class="trace-turn">
            <p v-if="turn.userText" class="trace-ask">{{ turn.userText }}</p>
            <p class="trace-say">{{ turn.reply || "……" }}</p>
          </div>
        </template>
      </div>
    </div>

    <aside class="trace-sides">
      <div class="trace-side">
        <span class="trace-side-k">她 · 这一段</span>
        <p class="trace-side-v">
          看 <b>{{ life.looks.her }}</b> 次 · 留 <b>{{ life.speaks.her }}</b> 句
        </p>
        <p v-if="herNote" class="trace-side-quote is-her">她：{{ herNote }}</p>
        <p v-if="inviteReply" class="trace-side-quote is-her">她刚才说：{{ inviteReply }}</p>
        <button
          v-if="canInvite"
          type="button"
          class="trace-invite"
          :disabled="inviting"
          @click="emit('invite')"
        >{{ inviting ? "她在想…" : "叫她留一句" }}</button>
        <p v-if="canInvite" class="trace-invite-tip">留不留由她定，她也可以拒绝。</p>
      </div>

      <div class="trace-side">
        <span class="trace-side-k">饲养员 · 这一段</span>
        <p class="trace-side-v">
          看 <b>{{ life.looks.keeper }}</b> 次 · 留 <b>{{ life.speaks.keeper }}</b> 句
        </p>
        <p class="trace-look-rule">停满 {{ lookSeconds }} 秒才算一次回看。</p>
        <p v-if="note" class="trace-side-quote">你：{{ note.text }}</p>
        <form class="trace-note-form" @submit.prevent="save">
          <input
            v-model="draft"
            class="trace-note-input"
            type="text"
            maxlength="200"
            :placeholder="note ? '改一句…' : '给这一段留一句…'"
            autocomplete="off"
          >
          <button type="submit" class="trace-note-save">记下</button>
          <button v-if="note" type="button" class="trace-note-save is-plain" @click="remove">
            撤回
          </button>
        </form>
      </div>
    </aside>
  </article>
</template>
