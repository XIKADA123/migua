import { computed, onBeforeUnmount, onMounted, ref } from "vue";

import { DEFAULT_ROUTE, VIEWS, readHash } from "../app/navigation";

// 手写 hash 路由：只负责当前路由与视图映射，Esc/菜单收起交给 App
export function useHashRoute() {
  const route = ref(readHash());

  const isScene = computed(() => route.value === DEFAULT_ROUTE);
  const currentComponent = computed(() => VIEWS[route.value] || null);

  function onHash() {
    route.value = readHash();
  }

  function navigate(key) {
    location.hash = `#/${key}`;
  }

  onMounted(() => {
    window.addEventListener("hashchange", onHash);
    if (!location.hash) location.hash = `#/${DEFAULT_ROUTE}`;
  });

  onBeforeUnmount(() => {
    window.removeEventListener("hashchange", onHash);
  });

  return { route, isScene, currentComponent, navigate };
}
