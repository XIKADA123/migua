<script setup>
defineProps({
  items: { type: Array, default: () => [] },
  limit: { type: Number, default: 0 },
});
</script>

<template>
  <ul class="learned-list">
    <li v-for="item in (limit ? items.slice(0, limit) : items)" :key="item.link || item.title">
      <a v-if="item.link" :href="item.link" target="_blank" rel="noreferrer">{{ item.title }}</a>
      <span v-else>{{ item.title }}</span>
      <em v-if="item.source">{{ item.source }}</em>
    </li>
    <li v-if="!items.length" class="empty-line">这一轮还没有学到可展示的条目。</li>
  </ul>
</template>
