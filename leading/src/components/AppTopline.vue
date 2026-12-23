<script setup>
import brandMark from "../assets/brand/miluan_totem.png";

defineProps({
  clock: { type: String, default: "" },
  menuOpen: { type: Boolean, default: false },
});

const emit = defineEmits(["home", "toggle-menu"]);
</script>

<template>
  <header class="topline">
    <button class="wordmark" v-magnetic="0.3" data-cursor="观测" @click="emit('home')">
      <img :src="brandMark" alt="">
      <span class="wm-text"><b class="wm-cn">麋鸹</b><em class="wm-en">MIGUA</em></span>
    </button>
    <div class="topline-right">
      <span class="clock">{{ clock }}</span>
      <button
        class="menu-toggle"
        v-magnetic="0.4"
        :class="{ open: menuOpen }"
        data-cursor="索引"
        @click="emit('toggle-menu')"
      >
        <span class="mt-text">{{ menuOpen ? "收起" : "索引" }}</span>
        <span class="mt-lines"><i></i><i></i></span>
      </button>
    </div>
  </header>
</template>
