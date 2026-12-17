// 程序化占位美术，全自绘，没用第三方素材。每层画在一张跟画布等大的透明 canvas 上，
// 坐标就是画布像素。换真实角色就把 manifest 里的 source 换成 png，这份可以直接删。

type DrawFn = (ctx: CanvasRenderingContext2D, w: number, h: number) => void;

const SKIN = '#ffe3d5';
const SKIN_LINE = '#e8b6a4';
const HAIR = '#7c89e6';
const HAIR_DARK = '#5c67c0';
const HAIR_LIGHT = '#9aa5f2';
const CLOTH = '#2f3a56';
const CLOTH_LIGHT = '#3d4a6b';
const IRIS = '#4a9df0';
const PUPIL = '#16304f';

function ellipse(
  ctx: CanvasRenderingContext2D,
  cx: number,
  cy: number,
  rx: number,
  ry: number,
  fill: string,
  stroke?: string,
  lineWidth = 3
): void {
  ctx.beginPath();
  ctx.ellipse(cx, cy, rx, ry, 0, 0, Math.PI * 2);
  ctx.fillStyle = fill;
  ctx.fill();
  if (stroke) {
    ctx.strokeStyle = stroke;
    ctx.lineWidth = lineWidth;
    ctx.stroke();
  }
}

function strokePath(
  ctx: CanvasRenderingContext2D,
  points: ReadonlyArray<readonly [number, number]>,
  color: string,
  lineWidth: number,
  cap: CanvasLineCap = 'round'
): void {
  ctx.beginPath();
  points.forEach(([x, y], i) => (i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y)));
  ctx.strokeStyle = color;
  ctx.lineWidth = lineWidth;
  ctx.lineCap = cap;
  ctx.lineJoin = 'round';
  ctx.stroke();
}

/** 一条平滑的二次贝塞尔：用作发丝、眉毛、闭眼线 */
function curve(
  ctx: CanvasRenderingContext2D,
  from: readonly [number, number],
  ctrl: readonly [number, number],
  to: readonly [number, number],
  color: string,
  lineWidth: number
): void {
  ctx.beginPath();
  ctx.moveTo(from[0], from[1]);
  ctx.quadraticCurveTo(ctrl[0], ctrl[1], to[0], to[1]);
  ctx.strokeStyle = color;
  ctx.lineWidth = lineWidth;
  ctx.lineCap = 'round';
  ctx.stroke();
}

/** 一片尖端朝下的发片 */
function strand(
  ctx: CanvasRenderingContext2D,
  x: number,
  top: number,
  width: number,
  length: number,
  color: string,
  curveX = 0
): void {
  ctx.beginPath();
  ctx.moveTo(x - width / 2, top);
  ctx.quadraticCurveTo(x - width / 2 + curveX, top + length * 0.55, x + curveX, top + length);
  ctx.quadraticCurveTo(x + width / 2 + curveX, top + length * 0.55, x + width / 2, top);
  ctx.closePath();
  ctx.fillStyle = color;
  ctx.fill();
}

const DRAW: Record<string, DrawFn> = {
  hair_back: (ctx) => {
    ellipse(ctx, 360, 400, 186, 258, HAIR_DARK);
    // 披到肩膀的两束后发
    strand(ctx, 214, 470, 96, 250, HAIR_DARK, -14);
    strand(ctx, 506, 470, 96, 250, HAIR_DARK, 14);
    ellipse(ctx, 360, 300, 150, 130, HAIR);
  },

  body: (ctx) => {
    // 脖子
    ctx.fillStyle = SKIN;
    ctx.fillRect(332, 430, 56, 92);
    ctx.strokeStyle = SKIN_LINE;
    ctx.lineWidth = 3;
    ctx.strokeRect(332, 430, 56, 92);
    // 躯干（上宽下窄的裙子）
    ctx.beginPath();
    ctx.moveTo(238, 520);
    ctx.quadraticCurveTo(360, 480, 482, 520);
    ctx.lineTo(500, 900);
    ctx.quadraticCurveTo(360, 930, 220, 900);
    ctx.closePath();
    ctx.fillStyle = CLOTH;
    ctx.fill();
    ctx.strokeStyle = '#1e2740';
    ctx.lineWidth = 4;
    ctx.stroke();
    // 领口
    ctx.beginPath();
    ctx.moveTo(300, 508);
    ctx.lineTo(360, 574);
    ctx.lineTo(420, 508);
    ctx.closePath();
    ctx.fillStyle = CLOTH_LIGHT;
    ctx.fill();
    // 手臂
    strand(ctx, 214, 520, 74, 300, CLOTH, -26);
    strand(ctx, 506, 520, 74, 300, CLOTH, 26);
  },

  face_base: (ctx) => {
    ellipse(ctx, 360, 336, 112, 134, SKIN, SKIN_LINE, 3.5);
    // 下巴一点点提亮，避免纯色平板感
    ellipse(ctx, 360, 420, 54, 34, '#ffece2');
  },

  blush: (ctx) => {
    ctx.globalAlpha = 0.42;
    ellipse(ctx, 288, 392, 34, 18, '#ff9fb0');
    ellipse(ctx, 432, 392, 34, 18, '#ff9fb0');
    ctx.globalAlpha = 1;
  },

  eye_L_open: (ctx) => drawOpenEye(ctx, 308, 344),
  eye_R_open: (ctx) => drawOpenEye(ctx, 412, 344),

  eye_L_closed: (ctx) => drawClosedEye(ctx, 308, 348),
  eye_R_closed: (ctx) => drawClosedEye(ctx, 412, 348),

  brow_L: (ctx) => curve(ctx, [276, 286], [308, 270], [340, 284], '#4a3f63', 8),
  brow_R: (ctx) => curve(ctx, [380, 284], [412, 270], [444, 286], '#4a3f63', 8),

  mouth_closed: (ctx) => curve(ctx, [344, 410], [360, 420], [376, 410], '#b4506a', 5),

  mouth_open: (ctx) => {
    ctx.beginPath();
    ctx.ellipse(360, 414, 20, 16, 0, 0, Math.PI * 2);
    ctx.fillStyle = '#8f3550';
    ctx.fill();
    ctx.beginPath();
    ctx.ellipse(360, 409, 13, 7, 0, 0, Math.PI * 2);
    ctx.fillStyle = '#d9708c';
    ctx.fill();
  },

  hair_bangs: (ctx) => {
    // 头顶主体
    ctx.beginPath();
    ctx.moveTo(250, 330);
    ctx.quadraticCurveTo(252, 176, 360, 172);
    ctx.quadraticCurveTo(468, 176, 470, 330);
    ctx.quadraticCurveTo(430, 268, 396, 300);
    ctx.quadraticCurveTo(378, 246, 360, 296);
    ctx.quadraticCurveTo(342, 246, 324, 300);
    ctx.quadraticCurveTo(290, 268, 250, 330);
    ctx.closePath();
    ctx.fillStyle = HAIR;
    ctx.fill();
    // 高光
    ctx.globalAlpha = 0.55;
    curve(ctx, [292, 236], [330, 206], [372, 214], HAIR_LIGHT, 10);
    ctx.globalAlpha = 1;
    // 发梢
    strand(ctx, 268, 300, 44, 78, HAIR, -6);
    strand(ctx, 452, 300, 44, 78, HAIR, 6);
  },

  hair_side_L: (ctx) => {
    strand(ctx, 246, 300, 62, 372, HAIR, -16);
    ctx.globalAlpha = 0.5;
    strand(ctx, 258, 320, 20, 300, HAIR_LIGHT, -8);
    ctx.globalAlpha = 1;
  },

  hair_side_R: (ctx) => {
    strand(ctx, 474, 300, 62, 372, HAIR, 16);
    ctx.globalAlpha = 0.5;
    strand(ctx, 462, 320, 20, 300, HAIR_LIGHT, 8);
    ctx.globalAlpha = 1;
  },

  ahoge: (ctx) => {
    ctx.beginPath();
    ctx.moveTo(378, 196);
    ctx.bezierCurveTo(392, 128, 452, 130, 436, 186);
    ctx.strokeStyle = HAIR;
    ctx.lineWidth = 13;
    ctx.lineCap = 'round';
    ctx.stroke();
  },
};

function drawOpenEye(ctx: CanvasRenderingContext2D, cx: number, cy: number): void {
  ellipse(ctx, cx, cy, 32, 38, '#fffaf6', '#3c3350', 3);
  ctx.save();
  ctx.beginPath();
  ctx.ellipse(cx, cy, 32, 38, 0, 0, Math.PI * 2);
  ctx.clip();
  ellipse(ctx, cx, cy + 4, 23, 28, IRIS);
  ellipse(ctx, cx, cy + 6, 12, 15, PUPIL);
  ellipse(ctx, cx - 8, cy - 8, 8, 9, '#ffffff');
  ctx.restore();
  // 上睫毛
  ctx.beginPath();
  ctx.arc(cx, cy, 34, Math.PI * 1.08, Math.PI * 1.92);
  ctx.strokeStyle = '#2b2540';
  ctx.lineWidth = 7;
  ctx.lineCap = 'round';
  ctx.stroke();
}

function drawClosedEye(ctx: CanvasRenderingContext2D, cx: number, cy: number): void {
  curve(ctx, [cx - 32, cy], [cx, cy + 20], [cx + 32, cy], '#2b2540', 7);
  strokePath(ctx, [[cx - 34, cy - 4], [cx - 40, cy - 14]], '#2b2540', 5);
}

export function drawBuiltinLayer(
  id: string,
  width: number,
  height: number
): HTMLCanvasElement {
  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext('2d');
  if (!ctx) throw new Error('Canvas 2D context unavailable');
  const fn = DRAW[id];
  if (!fn) {
    // 未知图层：留空，渲染出来是全透明，不会崩
    return canvas;
  }
  fn(ctx, width, height);
  return canvas;
}

export function builtinLayerIds(): string[] {
  return Object.keys(DRAW);
}
