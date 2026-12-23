<script setup>
import { shortStamp } from "../lib/format";

defineProps({
  nav: { type: Array, required: true },
  route: { type: String, default: "" },
  hintKey: { type: [String, null], default: null },
  hintText: { type: String, default: "" },
  thoughts: { type: Array, default: () => [] },
});

const apiDraft = defineModel("apiDraft", { type: String, default: "" });
const emit = defineEmits(["go", "hover", "apply-api"]);
</script>

<template>
  <nav class="menu">
    <div class="menu-list">
      <button
        v-for="(item, i) in nav"
        :key="item.key"
        class="menu-item"
        :class="{ active: route === item.key }"
        :style="{ '--i': i }"
        @mouseenter="emit('hover', item.key)"
        @click="emit('go', item.key)"
      >
        <span class="menu-idx">{{ item.idx }}</span>
        <span class="menu-label">{{ item.label }}</span>
        <span v-if="hintKey === item.key && hintText" class="menu-hint">{{ hintText }}</span>
      </button>
    </div>
    <div class="menu-side">
      <div class="menu-thoughts" v-if="thoughts.length">
        <span class="micro">最近在想</span>
        <button class="thought-row" v-for="item in thoughts" :key="item.ts" @click="emit('go', 'curiosity')">
          <time>{{ shortStamp(item.ts) }}</time>
          <p>{{ item.thought }}</p>
        </button>
      </div>
      <div class="menu-api">
        <input v-model="apiDraft" spellcheck="false" @keyup.enter="emit('apply-api')">
        <button @click="emit('apply-api')">连接</button>
      </div>
    </div>
  </nav>
</template>
