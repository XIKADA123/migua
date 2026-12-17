import { nextTick, onBeforeUnmount, ref } from "vue";

// useSweep：加载即书写，数据到达后等时钟走完当前这一趟再落定；时钟动画时长由 CSS 决定，须与 duration 对齐
export function useSweep(duration = 1200) {
  const sweeping = ref(true);
  let timer = 0;
  let pending = false;

  const reduced =
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function start() {
    pending = false;
    clearTimeout(timer);
    sweeping.value = true;
  }

  function onIteration() {
    if (pending) {
      pending = false;
      clearTimeout(timer);
      sweeping.value = false;
    }
  }

  function finishCycle() {
    if (reduced) {
      sweeping.value = false;
      return;
    }
    pending = true;
    timer = setTimeout(() => {
      if (pending) {
        pending = false;
        sweeping.value = false;
      }
    }, duration + 400);
  }

  onBeforeUnmount(() => clearTimeout(timer));

  return { sweeping, start, finishCycle, onIteration };
}

// useInkSweep：扫描头当一支笔循环扫，数据到达后从当前相位补完最后一趟，页面元素按 inkOrigin/inkSpan 跟在笔后浮现
export function useInkSweep({
  loop = 1600,
  minPass = 520,
  fade = 340,
  inset = 0,
  axis = "x",
  distance = null,
} = {}) {
  const sweeping = ref(true);
  const revealing = ref(false);
  const inking = ref(false);
  const inkOrigin = ref(0);
  const lit = ref(false);
  const inkSpan = ref(0);

  const reduced =
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  let head = null;
  let loopAnim = null;
  let passAnim = null;
  let timer = 0;
  let inkTimer = 0;
  let travelled = 1;
  let finishing = false;

  const move = (px) => (axis === "y" ? `translateY(${px}px)` : `translateX(${px}px)`);

  function travel() {
    if (typeof distance === "function") {
      const value = Number(distance());
      if (Number.isFinite(value) && value > 0) return value;
    }
    const parent = head?.parentElement;
    const size =
      (axis === "y" ? parent?.clientHeight : parent?.clientWidth) ||
      (typeof window !== "undefined" ? (axis === "y" ? window.innerHeight : window.innerWidth) : 640);
    return Math.max(1, size - inset * 2);
  }

  function attach(element) {
    // 重渲染时函数 ref 会再调一次，同一元素不重复接管，否则会打断正在扫的动画
    if (element && element === head) return;
    head = element || null;
    if (loopAnim) {
      loopAnim.cancel();
      loopAnim = null;
    }
    if (!head || reduced) return;
    head.style.transform = move(0);
    travelled = travel();
    loopAnim = head.animate(
      [{ transform: move(0) }, { transform: move(travelled) }],
      { duration: loop, iterations: Infinity, easing: "linear" },
    );
  }

  function start() {
    clearTimeout(timer);
    clearTimeout(inkTimer);
    timer = 0;
    inkTimer = 0;
    finishing = false;
    sweeping.value = true;
    revealing.value = false;
    inking.value = false;
    lit.value = false;
  }

  async function finish() {
    if (revealing.value) return;
    finishing = true;

    if (reduced || !head) {
      revealing.value = true;
      sweeping.value = false;
      inking.value = false;
      lit.value = true;
      return;
    }

    if (!loopAnim) {
      travelled = travel();
      loopAnim = { currentTime: 0, cancel() {} };
    }

    const raw = Number(loopAnim.currentTime);
    const phase = Number.isFinite(raw) ? ((raw % loop) + loop) % loop : 0;
    const origin = Math.min(1, Math.max(0, phase / loop));
    const from = origin * travelled;

    loopAnim?.pause?.();

    // 落点和时长必须先给页面再放内容：否则元素第一帧按 0 延迟亮一下，再被新延迟拉回起点（那一下就是闪暗）
    const remain = Math.max(minPass, (1 - origin) * loop);
    inkOrigin.value = origin;
    inkSpan.value = remain;
    inking.value = true;
    revealing.value = true;

    await nextTick();
    if (!head) {
      sweeping.value = false;
      inking.value = false;
      lit.value = true;
      return;
    }
    travelled = travel();

    loopAnim?.cancel?.();
    loopAnim = null;

    const fadeRatio = Math.min(0.4, fade / remain);
    passAnim = head.animate(
      [
        { transform: move(from), opacity: 1 },
        { transform: move(travelled), opacity: 1, offset: 1 - fadeRatio },
        { transform: move(travelled), opacity: 0 },
      ],
      { duration: remain, easing: "linear", fill: "forwards" },
    );

    timer = setTimeout(() => {
      timer = 0;
      sweeping.value = false;
      passAnim = null;
      head = null;
    }, remain + 40);
    inkTimer = setTimeout(() => {
      inkTimer = 0;
      inking.value = false;
      inkTimer = setTimeout(() => {
        inkTimer = 0;
        lit.value = true;
      }, 420);
    }, remain + 560);
  }

  onBeforeUnmount(() => {
    clearTimeout(timer);
    clearTimeout(inkTimer);
    loopAnim?.cancel();
    passAnim?.cancel();
  });

  return { sweeping, revealing, inking, inkOrigin, inkSpan, lit, start, finish, attach };
}

// useGrowSweep：知识页竖向线从头往下长，线尾带光点；未就绪慢循环，就绪后不等剩余相位，固定 passMs 提速收笔（靠近终点不会一闪而过）
export function useGrowSweep({
  loop = 2600,
  passMs = 700,
  fade = 240,
  ease = "cubic-bezier(0.16, 0.84, 0.24, 1)",
} = {}) {
  const sweeping = ref(true);
  const revealing = ref(false);
  const inking = ref(false);
  const inkOrigin = ref(0);
  const lit = ref(false);
  const inkSpan = ref(0);

  const reduced =
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  let line = null;
  let tip = null;
  let lineAnim = null;
  let tipAnim = null;
  let passLine = null;
  let passTip = null;
  let timer = 0;
  let inkTimer = 0;
  let finishing = false;
  let height = 1;

  function ready() {
    return Boolean(line && tip) && !reduced;
  }

  function measure() {
    height = Math.max(1, line?.parentElement?.clientHeight || 400);
  }

  function startLoop() {
    if (!ready() || finishing) return;
    lineAnim?.cancel();
    tipAnim?.cancel();
    measure();
    lineAnim = line.animate(
      [{ transform: "scaleY(0)" }, { transform: "scaleY(1)" }],
      { duration: loop, iterations: Infinity, easing: "linear" },
    );
    tipAnim = tip.animate(
      [{ transform: "translateY(0px)" }, { transform: `translateY(${height}px)` }],
      { duration: loop, iterations: Infinity, easing: "linear" },
    );
  }

  function attachLine(element) {
    if (element && element === line) return;
    line = element || null;
    startLoop();
  }

  function attachTip(element) {
    if (element && element === tip) return;
    tip = element || null;
    startLoop();
  }

  function start() {
    clearTimeout(timer);
    clearTimeout(inkTimer);
    timer = 0;
    inkTimer = 0;
    finishing = false;
    sweeping.value = true;
    revealing.value = false;
    inking.value = false;
    lit.value = false;
  }

  function finish() {
    if (revealing.value) return;
    finishing = true;

    if (!ready()) {
      revealing.value = true;
      sweeping.value = false;
      inking.value = false;
      lit.value = true;
      return;
    }

    if (!lineAnim || !tipAnim) {
      measure();
      lineAnim = { currentTime: 0, cancel() {} };
      tipAnim = { currentTime: 0, cancel() {} };
    }

    const raw = Number(lineAnim.currentTime);
    const origin = Number.isFinite(raw) ? (((raw % loop) + loop) % loop) / loop : 0;
    const remain = passMs;

    lineAnim.cancel?.();
    tipAnim.cancel?.();
    lineAnim = null;
    tipAnim = null;

    inkOrigin.value = origin;
    inkSpan.value = remain;
    inking.value = true;
    revealing.value = true;

    measure();

    const fadeRatio = Math.min(0.4, fade / remain);
    passLine = line.animate(
      [
        { transform: `scaleY(${origin})`, opacity: 1 },
        { transform: "scaleY(1)", opacity: 1, offset: 1 - fadeRatio },
        { transform: "scaleY(1)", opacity: 0 },
      ],
      { duration: remain, easing: ease, fill: "forwards" },
    );
    passTip = tip.animate(
      [
        { transform: `translateY(${origin * height}px)`, opacity: 1 },
        { transform: `translateY(${height}px)`, opacity: 1, offset: 1 - fadeRatio },
        { transform: `translateY(${height}px)`, opacity: 0 },
      ],
      { duration: remain, easing: ease, fill: "forwards" },
    );

    timer = setTimeout(() => {
      sweeping.value = false;
      passLine = null;
      passTip = null;
      line = null;
      tip = null;
    }, remain + 40);
    inkTimer = setTimeout(() => {
      inkTimer = 0;
      inking.value = false;
      inkTimer = setTimeout(() => {
        inkTimer = 0;
        lit.value = true;
      }, 420);
    }, remain + 520);
  }

  onBeforeUnmount(() => {
    clearTimeout(timer);
    clearTimeout(inkTimer);
    lineAnim?.cancel();
    tipAnim?.cancel();
    passLine?.cancel();
    passTip?.cancel();
  });

  return { sweeping, revealing, inking, inkOrigin, inkSpan, lit, start, finish, attachLine, attachTip };
}

// useOrbitSweep：探索页金色触角沿轮盘外圈绕行，最后一圈落在最外圈最新的念头上并淡出
export function useOrbitSweep({ loop = 2400, minPass = 720, fade = 320 } = {}) {
  const sweeping = ref(true);
  const revealing = ref(false);
  const inking = ref(false);
  const inkOrigin = ref(0);
  const lit = ref(false);
  const inkSpan = ref(0);

  const reduced =
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  let orbit = null;
  let loopAnim = null;
  let passAnim = null;
  let timer = 0;
  let inkTimer = 0;
  let finishing = false;

  function attach(element) {
    if (element && element === orbit) return;
    orbit = element || null;
    loopAnim?.cancel();
    loopAnim = null;
    if (!orbit || reduced) return;
    orbit.style.transform = "rotate(0deg)";
    loopAnim = orbit.animate(
      [{ transform: "rotate(0deg)" }, { transform: "rotate(360deg)" }],
      { duration: loop, iterations: Infinity, easing: "linear" },
    );
  }

  function start() {
    clearTimeout(timer);
    clearTimeout(inkTimer);
    timer = 0;
    inkTimer = 0;
    finishing = false;
    sweeping.value = true;
    revealing.value = false;
    inking.value = false;
    lit.value = false;
  }

  function finish() {
    if (revealing.value) return;
    finishing = true;

    if (reduced || !orbit) {
      revealing.value = true;
      sweeping.value = false;
      inking.value = false;
      lit.value = true;
      return;
    }

    if (!loopAnim) {
      loopAnim = { currentTime: 0, cancel() {} };
    }

    const raw = Number(loopAnim.currentTime);
    const origin = Number.isFinite(raw) ? (((raw % loop) + loop) % loop) / loop : 0;
    const remain = Math.max(minPass, (1 - origin) * loop);

    loopAnim.pause?.();
    loopAnim.cancel?.();
    loopAnim = null;

    inkOrigin.value = origin;
    inkSpan.value = remain;
    inking.value = true;
    revealing.value = true;

    const fadeRatio = Math.min(0.4, fade / remain);
    passAnim = orbit.animate(
      [
        { transform: `rotate(${origin * 360}deg)`, opacity: 1 },
        { transform: "rotate(360deg)", opacity: 1, offset: 1 - fadeRatio },
        { transform: "rotate(360deg)", opacity: 0 },
      ],
      { duration: remain, easing: "linear", fill: "forwards" },
    );

    timer = setTimeout(() => {
      sweeping.value = false;
      passAnim = null;
      orbit = null;
    }, remain + 40);
    inkTimer = setTimeout(() => {
      inkTimer = 0;
      inking.value = false;
      inkTimer = setTimeout(() => {
        inkTimer = 0;
        lit.value = true;
      }, 420);
    }, remain + 480);
  }

  onBeforeUnmount(() => {
    clearTimeout(timer);
    clearTimeout(inkTimer);
    loopAnim?.cancel();
    passAnim?.cancel();
  });

  return { sweeping, revealing, inking, inkOrigin, inkSpan, lit, start, finish, attach };
}
