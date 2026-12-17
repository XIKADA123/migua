<script setup>
defineProps({
  index: { type: String, default: "" },
  eyebrow: { type: String, default: "" },
  title: { type: String, default: "" },
  desc: { type: String, default: "" },
});
</script>

<template>
  <!-- 子页面不再放大号白标题，页名只留在左上角那行小字里；title 只给读屏和窗口标题用 -->
  <header class="page-head">
    <div class="page-head-main">
      <span v-if="eyebrow" class="page-kicker">{{ eyebrow }}</span>
      <h2 class="page-title-sr">{{ title }}</h2>
      <p v-if="desc">{{ desc }}</p>
    </div>
    <div class="page-head-side">
      <slot name="aside" />
    </div>
  </header>
</template>
