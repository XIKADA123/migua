import { onBeforeUnmount, onMounted, ref, watch } from "vue";

// 启动幕布：一直盖到人形素材真的上传完；兜底 9 秒，避免人形没加载成功时永远挡着
export function useBootVeil() {
  const booting = ref(true);
  let timer = 0;
  let bootAt = 0;

  function reveal() {
    // 启动遮罩至少要盖满 900ms；从挂载时刻算，而不是从素材就绪时刻算
    const left = 900 - (performance.now() - bootAt);
    clearTimeout(timer);
    timer = setTimeout(() => {
      booting.value = false;
    }, Math.max(0, left));
  }

  watch(booting, (on) => {
    if (on) return;
    window.__miluanBooted = true;
    window.dispatchEvent(new CustomEvent("miluan:booted"));
  });

  onMounted(() => {
    bootAt = performance.now();
    window.addEventListener("miluan:figure-ready", reveal, { once: true });
    timer = setTimeout(() => {
      booting.value = false;
    }, 9000);
  });

  onBeforeUnmount(() => {
    clearTimeout(timer);
    window.removeEventListener("miluan:figure-ready", reveal);
  });

  return { booting };
}
