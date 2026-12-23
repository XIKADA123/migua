import { onBeforeUnmount, ref, watch } from "vue";

import { NAV } from "../app/navigation";

// 索引悬停提示：逐字打出，换标签或移开时先逐字收回再打新的
export function useMenuHint(menuOpen) {
  const hovered = ref(null);
  const hintKey = ref(null);
  const hintText = ref("");
  let hintTimer = 0;

  function stopHint() {
    clearInterval(hintTimer);
    hintTimer = 0;
  }

  watch(
    () => (menuOpen.value ? hovered.value : null),
    (key) => {
      stopHint();
      if (!menuOpen.value) {
        hintKey.value = null;
        hintText.value = "";
        return;
      }
      const target = key || null;
      hintTimer = setInterval(() => {
        // 目标换了：先把当前这句从尾字撤回，收空了再换人（否则两句会叠在一起）
        if (hintKey.value !== target) {
          if (hintText.value) {
            hintText.value = hintText.value.slice(0, -1);
            return;
          }
          hintKey.value = target;
          if (!target) {
            stopHint();
            return;
          }
        }
        const item = NAV.find((n) => n.key === hintKey.value);
        const full = item ? item.desc : "";
        if (hintText.value.length >= full.length) {
          stopHint();
          return;
        }
        hintText.value = full.slice(0, hintText.value.length + 1);
      }, 40);
    },
    { immediate: true },
  );

  onBeforeUnmount(stopHint);

  return { hovered, hintKey, hintText, stopHint };
}
