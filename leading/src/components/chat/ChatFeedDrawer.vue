<script setup>
defineProps({
  pendingFeeds: { type: Array, default: () => [] },
  busyId: { type: String, default: "" },
  feeding: { type: Boolean, default: false },
});

const emit = defineEmits(["submit", "withdraw", "close"]);
const url = defineModel("url", { type: String, default: "" });
const note = defineModel("note", { type: String, default: "" });
</script>

<template>
  <ul v-if="pendingFeeds.length" class="trace-basket">
    <li v-for="row in pendingFeeds" :key="row.id">
      <span class="trace-basket-t">{{ row.title || row.url }}</span>
      <button
        type="button"
        class="trace-basket-x"
        :disabled="busyId === row.id"
        @click="emit('withdraw', row)"
      >{{ busyId === row.id ? "撤…" : "撤回" }}</button>
    </li>
  </ul>
  <div class="trace-feed">
    <input
      v-model="url"
      class="trace-feed-input"
      type="url"
      placeholder="链接，http/https"
      autocomplete="off"
      spellcheck="false"
      :disabled="feeding"
      @keydown.enter.prevent="emit('submit')"
    >
    <input
      v-model="note"
      class="trace-feed-note"
      type="text"
      placeholder="推荐语，可空"
      maxlength="80"
      autocomplete="off"
      :disabled="feeding"
      @keydown.enter.prevent="emit('submit')"
    >
    <button
      type="button"
      class="trace-feed-save"
      :disabled="feeding || !url.trim()"
      @click="emit('submit')"
    >{{ feeding ? "投喂中…" : "放下" }}</button>
    <button type="button" class="trace-feed-cancel" @click="emit('close')">算了</button>
  </div>
</template>
