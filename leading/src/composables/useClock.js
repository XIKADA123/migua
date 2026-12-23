import { onBeforeUnmount, onMounted, ref } from "vue";

// 顶栏固定时钟，每秒走一次
export function useClock() {
  const clock = ref("");
  let timer = 0;

  function tick() {
    const d = new Date();
    const p = (n) => String(n).padStart(2, "0");
    clock.value = `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
  }

  onMounted(() => {
    tick();
    timer = setInterval(tick, 1000);
  });

  onBeforeUnmount(() => {
    if (timer) clearInterval(timer);
  });

  return { clock };
}
