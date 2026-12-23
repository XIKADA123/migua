<script setup>
import { ref } from "vue";

defineProps({
  topicLabel: { type: String, default: "" },
  topicShown: { type: String, default: "" },
  answerMode: { type: Boolean, default: false },
  pendingTopic: { type: String, default: "" },
  sendTopic: { type: String, default: "" },
  inputPlaceholder: { type: String, default: "" },
  sending: { type: Boolean, default: false },
  awaiting: { type: Boolean, default: false },
  cancellingAsk: { type: Boolean, default: false },
  overLimit: { type: Boolean, default: false },
  inputHint: { type: String, default: "" },
  feedOpen: { type: Boolean, default: false },
  feedPending: { type: Number, default: 0 },
});

const emit = defineEmits(["cycle-topic", "enter", "toggle-feed", "cancel"]);
const question = defineModel("question", { type: String, default: "" });
const inputRef = ref(null);

function focus() {
  inputRef.value?.focus();
}

defineExpose({ focus });
</script>

<template>
  <div class="trace-rule" aria-hidden="true"></div>
  <div class="trace-form">
    <button
      type="button"
      class="trace-topic-mode-k"
      :class="{ 'is-on': sendTopic || answerMode }"
      :title="answerMode ? '正在回答她，话题跟着那道题走' : pendingTopic ? `已接「${pendingTopic}」` : sendTopic ? `接「${sendTopic}」` : '开一个新话题'"
      @click="emit('cycle-topic')"
    >{{ topicLabel }}</button>
    <span v-if="topicShown" class="trace-topic-name">「{{ topicShown }}」</span>
    <input
      ref="inputRef"
      v-model="question"
      class="trace-input"
      type="text"
      :placeholder="inputPlaceholder"
      autocomplete="off"
      spellcheck="false"
      :disabled="sending"
      :aria-busy="sending ? 'true' : 'false'"
      @keydown.enter="emit('enter', $event)"
    >
    <span
      class="trace-feed-open"
      :class="{ on: feedOpen }"
      role="button"
      tabindex="0"
      @click="emit('toggle-feed')"
      @keydown.enter.prevent="emit('toggle-feed')"
    >投喂{{ feedPending ? ` · ${feedPending}` : "" }}</span>
    <button
      v-if="awaiting"
      type="button"
      class="trace-her-topic is-plain"
      :disabled="cancellingAsk"
      @click="emit('cancel')"
    >取消</button>
    <span
      class="trace-enter"
      :class="{ over: overLimit, busy: sending }"
    >{{ inputHint }}</span>
  </div>
</template>

<style scoped>
/* 输入行的「取消」跟往来区同款，只是不跟输入框抢间距 */
.trace-form .trace-her-topic {
  flex: none;
  margin: 0;
}
/* 输入框左边一个按钮来回切：新话题 ↔ 接上一次；点了她抛的话题才是「已选择话题」 */
.trace-topic-mode-k {
  flex: none;
  padding: 0;
  border: 0;
  background: none;
  font-family: var(--sans);
  font-size: 12px;
  line-height: 1.8;
  color: rgba(171, 148, 122, 0.55);
  cursor: pointer;
}
.trace-topic-mode-k.is-on {
  color: rgba(216, 176, 106, 0.85);
}
.trace-topic-mode-k:hover {
  color: var(--gold-bright);
}
/* 按钮后面跟的话题名：接了哪一个，直接看见 */
.trace-topic-name {
  flex: none;
  max-width: 220px;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
  font-family: var(--sans);
  font-size: 12px;
  line-height: 1.8;
  color: rgba(171, 148, 122, 0.72);
}
</style>
