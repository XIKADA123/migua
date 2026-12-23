<script setup>
import { onBeforeUnmount, onMounted, ref, watch } from "vue";

import { NAV } from "./app/navigation";
import AppMenu from "./components/AppMenu.vue";
import AppTopline from "./components/AppTopline.vue";
import BootVeil from "./components/BootVeil.vue";
import Cursor from "./components/Cursor.vue";
import { useBootVeil } from "./composables/useBootVeil";
import { useClock } from "./composables/useClock";
import { useHashRoute } from "./composables/useHashRoute";
import { useMenuHint } from "./composables/useMenuHint";
import { useThoughts } from "./composables/useThoughts";
import { getApiBase, setApiBase } from "./lib/api";
import StatusPage from "./pages/StatusPage.vue";

const { route, isScene, currentComponent, navigate } = useHashRoute();
const { clock } = useClock();
const { booting } = useBootVeil();
const { thoughts, loadThoughts } = useThoughts();

const menuOpen = ref(false);
const apiDraft = ref(getApiBase());
const { hovered, hintKey, hintText } = useMenuHint(menuOpen);

function go(key) {
  navigate(key);
  menuOpen.value = false;
}

function toggleMenu() {
  menuOpen.value = !menuOpen.value;
}

function applyApi() {
  setApiBase(apiDraft.value);
  location.reload();
}

function onKey(e) {
  if (e.key !== "Escape") return;
  menuOpen.value = false;
  if (!isScene.value) go("status");
}

watch(isScene, (scene) => {
  document.body.style.overflow = scene && !menuOpen.value ? "hidden" : "";
});

watch(menuOpen, (open) => {
  document.body.style.overflow = open || isScene.value ? "hidden" : "";
  if (open) {
    loadThoughts();
  } else {
    hovered.value = null;
  }
});

onMounted(() => {
  window.addEventListener("keydown", onKey);
  document.body.style.overflow = "hidden";
});

onBeforeUnmount(() => {
  window.removeEventListener("keydown", onKey);
  document.body.style.overflow = "";
});
</script>

<template>
  <Cursor />

  <transition name="veil">
    <BootVeil v-if="booting" />
  </transition>

  <!-- 常驻生命体场景：切页不销毁，只退成背景，否则每次切页粒子都要重采样 -->
  <StatusPage :ambient="!isScene" :interactive="isScene && !menuOpen" />

  <AppTopline
    :clock="clock"
    :menu-open="menuOpen"
    @home="go('status')"
    @toggle-menu="toggleMenu"
  />

  <transition name="sheet">
    <div v-if="!isScene" class="sheet">
      <div class="sheet-body">
        <component :is="currentComponent" :key="route"></component>
      </div>
    </div>
  </transition>

  <transition name="menu">
    <AppMenu
      v-if="menuOpen"
      v-model:api-draft="apiDraft"
      :nav="NAV"
      :route="route"
      :hint-key="hintKey"
      :hint-text="hintText"
      :thoughts="thoughts"
      @go="go"
      @hover="hovered = $event"
      @apply-api="applyApi"
    />
  </transition>
</template>
