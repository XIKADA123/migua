import type { AvatarManifest, LayerSourceMap, LayerSpec } from './types';

// 占位角色「阿绫」的图层表，手写的示例素材，画布 720×960。
// 换真实角色就按自己的画布重填坐标和权重，再把 SOURCES 改成 kind:'png'。

const LAYERS: readonly LayerSpec[] = [
  // ---- 后发：在身体后面，轻微跟头 ----
  {
    id: 'hair_back',
    zIndex: 0,
    pivot: [360, 470],
    headWeight: 0.25,
    parallax: 0.18,
    bendAmp: 6,
    grid: [4, 10],
  },

  // ---- 身体：脖子 + 躯干 + 手臂，随呼吸起伏 ----
  {
    id: 'body',
    zIndex: 1,
    pivot: [360, 780],
    parallax: 0.45,
    breathWeight: 1,
    grid: [3, 8],
  },

  // ---- 脸底：整张脸跟着头转 ----
  { id: 'face_base', zIndex: 2, pivot: [360, 470], headWeight: 1, parallax: 1, grid: [4, 4] },
  { id: 'blush', zIndex: 3, pivot: [360, 470], headWeight: 1, parallax: 1, grid: [2, 2] },

  // ---- 眼睛：闭眼层 / 睁眼层交叉淡入，并随视线位移 ----
  { id: 'eye_L_closed', zIndex: 4, pivot: [360, 470], headWeight: 1, parallax: 1, gazeWeight: 10, blend: { param: 'blink', mode: 'alt' } },
  { id: 'eye_R_closed', zIndex: 5, pivot: [360, 470], headWeight: 1, parallax: 1, gazeWeight: 10, blend: { param: 'blink', mode: 'alt' } },
  { id: 'eye_L_open', zIndex: 6, pivot: [360, 470], headWeight: 1, parallax: 1, gazeWeight: 10, blend: { param: 'blink', mode: 'base' } },
  { id: 'eye_R_open', zIndex: 7, pivot: [360, 470], headWeight: 1, parallax: 1, gazeWeight: 10, blend: { param: 'blink', mode: 'base' } },

  // ---- 眉毛：抬眉时上移 ----
  { id: 'brow_L', zIndex: 8, pivot: [360, 470], headWeight: 1, parallax: 1, gazeWeight: 2, raiseWeight: 9, grid: [2, 2] },
  { id: 'brow_R', zIndex: 9, pivot: [360, 470], headWeight: 1, parallax: 1, gazeWeight: 2, raiseWeight: 9, grid: [2, 2] },

  // ---- 嘴：闭嘴 / 张嘴交叉淡入，微笑时嘴角上提 ----
  { id: 'mouth_closed', zIndex: 10, pivot: [360, 470], headWeight: 1, parallax: 1, smileWeight: 4, blend: { param: 'mouthOpen', mode: 'base' } },
  { id: 'mouth_open', zIndex: 11, pivot: [360, 470], headWeight: 1, parallax: 1, smileWeight: 2, blend: { param: 'mouthOpen', mode: 'alt' } },

  // ---- 前发 / 鬓发 / 呆毛：弯曲幅度最大，负责“灵动”观感 ----
  { id: 'hair_side_L', zIndex: 12, pivot: [360, 470], headWeight: 0.9, parallax: 0.9, bendAmp: 10, grid: [4, 10] },
  { id: 'hair_side_R', zIndex: 13, pivot: [360, 470], headWeight: 0.9, parallax: 0.9, bendAmp: 10, grid: [4, 10] },
  { id: 'hair_bangs', zIndex: 14, pivot: [360, 470], headWeight: 1, parallax: 1, bendAmp: 5, grid: [6, 6] },
  { id: 'ahoge', zIndex: 15, pivot: [392, 210], headWeight: 1, parallax: 1, bendAmp: 16, grid: [4, 8] },
];

export const AVATAR_MANIFEST: AvatarManifest = {
  name: '阿绫（程序化占位素材）',
  canvas: { width: 720, height: 960 },
  layers: LAYERS,
};

// 每层用哪种素材。换真实角色改成 { kind: 'png', src: './xxx.png' }，
// PNG 要跟画布同尺寸、背景透明。
export const LAYER_SOURCES: LayerSourceMap = Object.fromEntries(
  LAYERS.map((l) => [l.id, { kind: 'builtin', draw: l.id } as const])
);
