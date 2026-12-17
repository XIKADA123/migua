// 四角显示的是偏移量（真值 - 50）；体感只修形，不改判读、决策和账本
function ratio(value) {
  const n = Math.min(100, Math.max(0, Number(value) || 0));
  return (n - 50) / 50;
}

// 专注最影响体感，饱腹次之，疲惫反向拉低：bias = 0.5*focus + 0.3*satiety - 0.4*fatigue
export function bodyBias(status = {}) {
  return 0.5 * ratio(status.focus) + 0.3 * ratio(status.satiety) - 0.4 * ratio(status.fatigue);
}

export function displayOffset(value, bias = 0) {
  const real = Math.min(50, Math.max(-50, Math.round(Number(value) || 0) - 50));
  const shown = real * (1 + 0.12 * bias);
  const low = Math.max(-50, real - 1.5);
  const high = Math.min(50, real + 1.5);
  return Math.min(high, Math.max(low, shown));
}
