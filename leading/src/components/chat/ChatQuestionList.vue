<script setup>
import { qBeliefWord, qLanded, qPersuaded } from "../../lib/chatQuestions";

const props = defineProps({
  questions: { type: Array, default: () => [] },
  visibleQuestions: { type: Array, default: () => [] },
  hiddenQCount: { type: Number, default: 0 },
  qShowAll: { type: Boolean, default: false },
  answeringQuestion: { type: Object, default: null },
  question: { type: String, default: "" },
  qBusy: { type: Boolean, default: false },
  maxAnswerChars: { type: Number, required: true },
});

const emit = defineEmits(["answer", "cancel-answer", "use-topic", "dismiss", "withdraw", "toggle-all"]);

// 正在作答的那条直接顶着「正在回答她」，取消后自然回到「她在问你」
function qKicker(row) {
  if (props.answeringQuestion?.id === row?.id) return "正在回答她";
  return row?.status === "asking" ? "她在问你" : "她问过";
}
</script>

<template>
  <div v-if="questions.length" class="trace-questions">
    <p
      v-for="q in visibleQuestions"
      :key="q.id"
      class="trace-her-wait"
      :data-status="q.status"
    >
      <span class="trace-her-wait-k">{{ qKicker(q) }}</span>

      <!-- 字本身就是动作：点问题 = 回答 / 当话题聊 / 去改口，点正在答的那句 = 取消 -->
      <template v-if="answeringQuestion?.id === q.id">
        <button type="button" class="trace-her-topic is-on" @click="emit('cancel-answer')">「{{ q.question }}」</button>
        <span class="trace-q-count">{{ question.length }}/{{ maxAnswerChars }}</span>
      </template>
      <template v-else-if="q.status === 'asking'">
        <button type="button" class="trace-her-topic" @click="emit('answer', q)">「{{ q.question }}」</button>
      </template>
      <template v-else-if="q.status === 'read' && qPersuaded(q)">
        <a
          v-if="qLanded(q)"
          class="trace-her-topic"
          :href="qLanded(q).to"
        >「{{ q.question }}」</a>
        <span v-else class="trace-her-tip">「{{ q.question }}」</span>
      </template>
      <template v-else-if="q.status === 'read'">
        <button
          type="button"
          class="trace-her-topic"
          :disabled="qBusy"
          @click="emit('use-topic', q)"
        >「{{ q.question }}」</button>
      </template>
      <template v-else>
        <span class="trace-her-tip">「{{ q.question }}」</span>
      </template>

      <span v-if="q.topic" class="trace-her-tip">· {{ q.topic }}</span>

      <template v-if="q.status === 'answered'">
        <span class="trace-her-tip">你答「{{ q.answer?.answer }}」</span>
        <span class="trace-q-state">等她读…</span>
        <button
          type="button"
          class="trace-her-topic is-plain"
          :disabled="qBusy || !q.answer?.id"
          @click="emit('withdraw', q)"
        >撤回回答</button>
        <button
          type="button"
          class="trace-her-topic is-plain"
          :disabled="qBusy"
          @click="emit('dismiss', q)"
        >不理</button>
      </template>
      <template v-else-if="q.status === 'read'">
        <span v-if="q.answer?.reply" class="trace-her-tip">「{{ q.answer.reply }}」</span>
        <span class="trace-q-state" :data-belief="q.answer?.belief">{{ qBeliefWord(q.answer) }}</span>
        <template v-if="qPersuaded(q)">
          <span class="trace-her-tip">{{ qLanded(q)?.word || "已记进旧简" }}</span>
          <span v-if="qLanded(q)" class="trace-her-tip">点问题去改口。</span>
        </template>
        <template v-else>
          <span class="trace-her-tip">点问题当话题聊。</span>
          <button
            type="button"
            class="trace-her-topic is-plain"
            :disabled="qBusy"
            @click="emit('dismiss', q)"
          >不理</button>
        </template>
      </template>
      <template v-else-if="q.status === 'asking'">
        <button
          type="button"
          class="trace-her-topic is-plain"
          :disabled="qBusy"
          @click="emit('dismiss', q)"
        >不理</button>
      </template>
    </p>
    <button
      v-if="hiddenQCount"
      type="button"
      class="trace-q-more"
      @click="emit('toggle-all')"
    >{{ qShowAll ? "只看最近的" : `更早的 ${hiddenQCount} 条` }}</button>
  </div>
</template>

<style scoped>
/* 往来区是正常流：话题、她接着说、她的问题都按同一行排，按钮一律挂在行尾 */
.trace-questions {
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-width: 72ch;
}
/* 还在等她回答的那条把标签提亮，和「她留了个话」那种闲聊区分开 */
.trace-her-wait[data-status="asking"] .trace-her-wait-k {
  color: #b58a3a;
}
.trace-q-count {
  margin-right: 8px;
  font-family: var(--mono);
  font-size: 10px;
  color: rgba(171, 148, 122, 0.45);
}
.trace-q-state {
  margin-right: 8px;
  font-family: var(--sans);
  font-size: 12px;
  color: rgba(171, 148, 122, 0.55);
}
.trace-q-state[data-belief="believe"] {
  color: #4a8a5a;
}
.trace-q-state[data-belief="doubt"] {
  color: #b55a5a;
}
.trace-q-more {
  align-self: flex-start;
  padding: 0;
  border: 0;
  background: none;
  font-family: var(--mono);
  font-size: 10px;
  letter-spacing: 0.08em;
  color: rgba(171, 148, 122, 0.5);
  cursor: pointer;
}
.trace-q-more:hover {
  color: var(--gold);
}
.trace-questions a.trace-her-topic {
  text-decoration: none;
}
</style>
