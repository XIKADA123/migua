import type { AvatarManifest, LayerAnim, LayerSourceMap, LayerSpec } from './types';

// 麋鸹：80 层，1775×2368，五官按最新 PSD 重出并对齐。
// 头部层跟 headYaw/Pitch/Roll 转，发丝用 sway 弯；眼睛拆成睁/闭件交叉淡入，
// 嘴巴 mouthShape 切五帧 + 吐舌，张嘴后交给动态嘴唇 / 口腔 / 虎牙 / 舌头。
const CANVAS = { width: 1775, height: 2368 } as const;
const HEAD_PIVOT = [880, 428] as const;
const BODY_PIVOT = [880, 900] as const;
const MOUTH_PIVOT = [884, 320] as const;

/** 头部组：跟随头部旋转的层。 */
const HEAD_IDS = new Set([
  'bangs_L', 'bangs_R', 'bangs_mid',
  'ear_feather_L', 'ear_feather_R',
  'hair_back', 'hair_top',
  'head', 'neck', 'nose',
  'side_hair_L', 'side_hair_R',
]);

// 发丝 / 耳羽的摆幅（px，画布坐标）。画布会缩到 ~720 高，得给足才看得见。
const HAIR_AMP: Record<string, number> = {
  hair_back: 24,
  hair_top: 13,
  side_hair_L: 22,
  side_hair_R: 22,
  bangs_L: 11,
  bangs_R: 11,
  bangs_mid: 12,
  ear_feather_L: 10,
  ear_feather_R: 10,
};

/** 身体层的摆动幅度（px，画布坐标）。越大摆得越明显。 */
const SWAY_BODY: Record<string, number> = {
  collar_L: 12, collar_R: 12,
  collar_L_2: 14, collar_R_2: 14,
  sleeve_L: 13, sleeve_R: 13,
  cuff_feather_L: 18, cuff_feather_R: 18,
  skirt_inner: 16, skirt_outer: 22, skirt_bottom: 28,
  wing_R: 18, wing_R_2: 18,
  pendant_rope: 20, pendant_rope_2: 15, pendant_chain: 11, pendant_ring: 16,
  knot_R: 11, tail_R: 15,
  robe_body: 6, inner_top: 6, torso: 5,
};

/** 身体层的呼吸起伏权重（0..1）。 */
const BREATH_BODY: Record<string, number> = {
  torso: 0.6,
  inner_top: 0.6,
  robe_body: 0.55,
  skirt_inner: 0.5,
  skirt_outer: 0.5,
  skirt_bottom: 0.5,
  sleeve_L: 0.4,
  sleeve_R: 0.4,
};

/** 眨眼：从 0 开始就反应（不再是 0.82），左右眼分开驱动。 */
const BLINK_L: LayerAnim = { param: 'blinkL', from: 0, to: 1, alpha: [1, 0] };
const BLINK_R: LayerAnim = { param: 'blinkR', from: 0, to: 1, alpha: [1, 0] };
/** 整帧眼表情没法单独压眼睛，闭眼时整帧淡出，交给下面的闭眼帧。 */
const EXPR_BLINK: LayerAnim = { param: 'blink', from: 0.2, to: 0.5, alpha: [1, 0] };
const EXPR_PIVOT = [880, 245] as const;
/** 左右闭眼帧：睁眼件淡出的同时，这一层淡入，闭眼不再"眼睛消失"。 */
const CLOSED_L: LayerAnim = { param: 'blinkL', from: 0, to: 1, alpha: [0, 1] };
const CLOSED_R: LayerAnim = { param: 'blinkR', from: 0, to: 1, alpha: [0, 1] };

// 嘴部即时形变：拖任一嘴部滑块都能看到口型帧的反应。
// 张嘴时静态帧淡出，交给下面那组动态嘴唇层成形。
const MOUTH_REACT: readonly LayerAnim[] = [
  { param: 'mouthForm', from: -1, to: 1, rot: 6 },
  { param: 'mouthX', from: -1, to: 1, dx: 6 },
  { param: 'mouthPout', from: 0, to: 1, sx: 0.7, sy: 1.3 },
];

/** 选中「动态嘴」（mouthShape=6）时静态口型帧淡出，全部交给动态嘴；动态嘴部件只在该模式下出现。 */

interface Part {
  readonly id: string;
  readonly bounds: readonly [number, number, number, number];
  readonly grid: readonly [number, number];
  readonly anim?: readonly LayerAnim[];
  readonly clipBy?: string;
  readonly gazeWeight?: number;
  readonly animPivot?: readonly [number, number];
}

const PARTS: readonly Part[] = [
  { id: 'crotch', bounds: [681, 900, 412, 469], grid: [8, 10], anim: undefined },
  { id: 'leg_R_lower', bounds: [977, 2059, 87, 173], grid: [6, 6], anim: undefined },
  { id: 'shoe_R', bounds: [967, 2129, 167, 182], grid: [6, 6], anim: undefined },
  { id: 'leg_R_thigh', bounds: [891, 963, 203, 693], grid: [10, 14], anim: undefined },
  { id: 'leg_L_thigh', bounds: [669, 1001, 214, 669], grid: [10, 14], anim: undefined },
  { id: 'leg_L_lower', bounds: [737, 2043, 70, 127], grid: [6, 6], anim: undefined },
  { id: 'shoe_L', bounds: [640, 2139, 179, 162], grid: [6, 6], anim: undefined },
  { id: 'arm_L', bounds: [563, 411, 221, 609], grid: [10, 14], anim: undefined },
  { id: 'arm_R', bounds: [989, 411, 226, 618], grid: [10, 14], anim: undefined },
  { id: 'torso', bounds: [636, 334, 487, 638], grid: [10, 14], anim: undefined },
  { id: 'hair_back', bounds: [567, 43, 635, 921], grid: [10, 14], anim: undefined },
  { id: 'collar_L', bounds: [493, 386, 381, 508], grid: [10, 14], anim: undefined },
  { id: 'collar_R', bounds: [877, 384, 395, 512], grid: [10, 14], anim: undefined },
  { id: 'neck', bounds: [804, 265, 152, 194], grid: [6, 6], anim: undefined },
  { id: 'ear_feather_R', bounds: [974, 231, 150, 166], grid: [6, 6], anim: undefined },
  { id: 'ear_feather_L', bounds: [653, 263, 134, 139], grid: [6, 6], anim: undefined },
  { id: 'head', bounds: [763, 117, 237, 240], grid: [6, 6], anim: undefined },
  { id: 'mouth_4', bounds: [860, 308, 42, 29], grid: [4, 4], animPivot: MOUTH_PIVOT,
    anim: [{ param: 'mouthShape', from: 3.5, to: 4, alpha: [0, 1] }, { param: 'mouthShape', from: 4, to: 4.5, alpha: [1, 0] }, { param: 'mouthShape', from: 5.5, to: 6, alpha: [1, 0] }, ...MOUTH_REACT] },
  { id: 'mouth_0', bounds: [870, 313, 22, 23], grid: [4, 4], animPivot: MOUTH_PIVOT,
    anim: [{ param: 'mouthShape', from: -0.5, to: 0, alpha: [0, 1] }, { param: 'mouthShape', from: 0, to: 0.5, alpha: [1, 0] }, { param: 'mouthShape', from: 5.5, to: 6, alpha: [1, 0] }, ...MOUTH_REACT] },
  { id: 'mouth_1', bounds: [864, 313, 34, 20], grid: [4, 4], animPivot: MOUTH_PIVOT,
    anim: [{ param: 'mouthShape', from: 0.5, to: 1, alpha: [0, 1] }, { param: 'mouthShape', from: 1, to: 1.5, alpha: [1, 0] }, { param: 'mouthShape', from: 5.5, to: 6, alpha: [1, 0] }, ...MOUTH_REACT] },
  { id: 'mouth_3', bounds: [868, 306, 28, 28], grid: [4, 4], animPivot: MOUTH_PIVOT,
    anim: [{ param: 'mouthShape', from: 2.5, to: 3, alpha: [0, 1] }, { param: 'mouthShape', from: 3, to: 3.5, alpha: [1, 0] }, { param: 'mouthShape', from: 5.5, to: 6, alpha: [1, 0] }, ...MOUTH_REACT] },
  { id: 'mouth_2', bounds: [868, 311, 30, 17], grid: [4, 4], animPivot: MOUTH_PIVOT,
    anim: [{ param: 'mouthShape', from: 1.5, to: 2, alpha: [0, 1] }, { param: 'mouthShape', from: 2, to: 2.5, alpha: [1, 0] }, { param: 'mouthShape', from: 5.5, to: 6, alpha: [1, 0] }, ...MOUTH_REACT] },
  // 吐舌帧（mouthShape=5）是完整固定嘴型，单独一层，不需要底唇
  { id: 'mouth_tongue', bounds: [869, 319, 26, 17], grid: [4, 4], animPivot: MOUTH_PIVOT,
    anim: [{ param: 'mouthShape', from: 4.5, to: 5, alpha: [0, 1] }, { param: 'mouthShape', from: 5, to: 5.5, alpha: [1, 0] }, { param: 'mouthShape', from: 5.5, to: 6, alpha: [1, 0] }, ...MOUTH_REACT] },
  // ---- 动态嘴：仅在 mouthShape=6（动态嘴）出现，只有它能张嘴 ----
  { id: 'mouth_inside', bounds: [869, 320, 24, 11], grid: [4, 4], animPivot: MOUTH_PIVOT,
    anim: [{ param: 'mouthShape', from: 5.5, to: 6, alpha: [0, 1] }, { param: 'mouthOpen', from: 0.2, to: 0.5, alpha: [0, 1] }, { param: 'mouthOpen', from: 0, to: 1, sy: 2.1, dy: 1 }, ...MOUTH_REACT] },
  { id: 'mouth_tongue_dyn', bounds: [872, 323, 19, 12], grid: [4, 4], animPivot: MOUTH_PIVOT,
    anim: [{ param: 'mouthShape', from: 5.5, to: 6, alpha: [0, 1] }, { param: 'mouthOpen', from: 0.3, to: 0.6, alpha: [0, 1] }, { param: 'mouthOpen', from: 0, to: 1, dy: 3, sy: 1.3 }, ...MOUTH_REACT] },
  { id: 'mouth_fang', bounds: [889, 319, 5, 10], grid: [2, 2], animPivot: MOUTH_PIVOT,
    anim: [{ param: 'mouthShape', from: 5.5, to: 6, alpha: [0, 1] }, { param: 'mouthOpen', from: 0.55, to: 0.85, alpha: [0, 1] }, { param: 'mouthOpen', from: 0, to: 1, dy: 2 }] },
  { id: 'mouth_lip_lower', bounds: [873, 327, 18, 7], grid: [4, 4], animPivot: MOUTH_PIVOT,
    anim: [{ param: 'mouthShape', from: 5.5, to: 6, alpha: [0, 1] }, { param: 'mouthOpen', from: 0.3, to: 0.65, alpha: [0, 1] }, { param: 'mouthOpen', from: 0, to: 1, dy: 9, sy: 1.1 }, ...MOUTH_REACT] },
  { id: 'mouth_lip_upper', bounds: [869, 315, 26, 7], grid: [4, 4], animPivot: MOUTH_PIVOT,
    anim: [{ param: 'mouthShape', from: 5.5, to: 6, alpha: [0, 1] }, { param: 'mouthOpen', from: 0.3, to: 0.65, alpha: [0, 1] }, { param: 'mouthOpen', from: 0, to: 1, dy: -3 }, ...MOUTH_REACT] },
  { id: 'mouth_closed', bounds: [872, 319, 18, 8], grid: [4, 4], animPivot: MOUTH_PIVOT,
    anim: [{ param: 'mouthShape', from: 5.5, to: 6, alpha: [0, 1] }, { param: 'mouthOpen', from: 0.35, to: 0.6, alpha: [1, 0] }] },
  { id: 'mouth_line', bounds: [869, 317, 25, 12], grid: [4, 4], animPivot: MOUTH_PIVOT,
    anim: [{ param: 'mouthShape', from: 5.5, to: 6, alpha: [0, 1] }, { param: 'mouthOpen', from: 0.35, to: 0.6, alpha: [1, 0] }, ...MOUTH_REACT] },
  { id: 'expr_5', bounds: [794, 230, 170, 33], grid: [6, 6], animPivot: EXPR_PIVOT, anim: [{ param: 'exprIndex', from: 4.5, to: 5, alpha: [0, 1] }, { param: 'exprIndex', from: 5, to: 5.5, alpha: [1, 0] }, EXPR_BLINK] },
  { id: 'expr_4', bounds: [785, 198, 186, 68], grid: [6, 6], animPivot: EXPR_PIVOT, anim: [{ param: 'exprIndex', from: 3.5, to: 4, alpha: [0, 1] }, { param: 'exprIndex', from: 4, to: 4.5, alpha: [1, 0] }, EXPR_BLINK] },
  { id: 'expr_3', bounds: [792, 219, 181, 45], grid: [6, 6], animPivot: EXPR_PIVOT, anim: [{ param: 'exprIndex', from: 2.5, to: 3, alpha: [0, 1] }, { param: 'exprIndex', from: 3, to: 3.5, alpha: [1, 0] }, EXPR_BLINK] },
  { id: 'expr_1', bounds: [790, 210, 183, 56], grid: [6, 6], animPivot: EXPR_PIVOT, anim: [{ param: 'exprIndex', from: 0.5, to: 1, alpha: [0, 1] }, { param: 'exprIndex', from: 1, to: 1.5, alpha: [1, 0] }, EXPR_BLINK] },
  { id: 'expr_2', bounds: [792, 195, 178, 67], grid: [6, 6], animPivot: EXPR_PIVOT, anim: [{ param: 'exprIndex', from: 1.5, to: 2, alpha: [0, 1] }, { param: 'exprIndex', from: 2, to: 2.5, alpha: [1, 0] }, EXPR_BLINK] },
  { id: 'expr_0', bounds: [796, 206, 170, 51], grid: [6, 6], animPivot: EXPR_PIVOT, anim: [{ param: 'exprIndex', from: 0, to: 0.01, alpha: [0, 0] }, EXPR_BLINK] },
  { id: 'eye_R_sclera', bounds: [903, 235, 47, 20], grid: [4, 4], anim: [{ param: 'exprIndex', from: 0, to: 0.5, alpha: [1, 0] }, BLINK_R] },
  { id: 'eye_R_iris', bounds: [911, 235, 24, 20], grid: [4, 4], anim: [{ param: 'exprIndex', from: 0, to: 0.5, alpha: [1, 0] }, BLINK_R, { param: 'eyeWide', from: 0, to: 1, sx: 0.92, sy: 0.92 }] },
  { id: 'eye_R_highlight', bounds: [924, 237, 6, 5], grid: [2, 2], anim: [{ param: 'exprIndex', from: 0, to: 0.5, alpha: [1, 0] }, BLINK_R, { param: 'eyeWide', from: 0, to: 1, sx: 0.92, sy: 0.92 }] },
  { id: 'brow_R', bounds: [910, 222, 38, 7], grid: [4, 4], anim: [{ param: 'exprIndex', from: 0, to: 0.5, alpha: [1, 0] }, { param: 'browAngle', from: 0, to: 1, rot: 8 }, { param: 'browAngle', from: 0, to: -1, rot: -8 }, { param: 'browRaise', from: 0, to: 1, dy: -3 }, { param: 'browRaise', from: 0, to: -1, dy: 3 }] },
  { id: 'eye_R_lash_upper', bounds: [900, 229, 60, 25], grid: [4, 4], anim: [{ param: 'exprIndex', from: 0, to: 0.5, alpha: [1, 0] }, BLINK_R, { param: 'eyeWide', from: 0, to: 1, dy: -1.5 }] },
  { id: 'eye_R_lash_lower', bounds: [910, 251, 32, 5], grid: [4, 4], anim: [{ param: 'exprIndex', from: 0, to: 0.5, alpha: [1, 0] }, BLINK_R, { param: 'eyeSmile', from: 0, to: 1, dy: -2 }] },
  { id: 'eye_closed_R', bounds: [902, 236, 64, 37], grid: [6, 6], animPivot: EXPR_PIVOT, anim: [CLOSED_R] },
  { id: 'brow_L', bounds: [810, 224, 38, 9], grid: [4, 4], anim: [{ param: 'exprIndex', from: 0, to: 0.5, alpha: [1, 0] }, { param: 'browAngle', from: 0, to: 1, rot: -8 }, { param: 'browAngle', from: 0, to: -1, rot: 8 }, { param: 'browRaise', from: 0, to: 1, dy: -3 }, { param: 'browRaise', from: 0, to: -1, dy: 3 }] },
  { id: 'eye_L_sclera', bounds: [807, 238, 47, 20], grid: [4, 4], anim: [{ param: 'exprIndex', from: 0, to: 0.5, alpha: [1, 0] }, BLINK_L] },
  { id: 'eye_L_iris', bounds: [821, 238, 24, 20], grid: [4, 4], anim: [{ param: 'exprIndex', from: 0, to: 0.5, alpha: [1, 0] }, BLINK_L, { param: 'eyeWide', from: 0, to: 1, sx: 0.92, sy: 0.92 }] },
  { id: 'eye_L_highlight', bounds: [827, 240, 6, 4], grid: [2, 2], anim: [{ param: 'exprIndex', from: 0, to: 0.5, alpha: [1, 0] }, BLINK_L, { param: 'eyeWide', from: 0, to: 1, sx: 0.92, sy: 0.92 }] },
  { id: 'eye_L_lash_upper', bounds: [796, 231, 61, 21], grid: [4, 4], anim: [{ param: 'exprIndex', from: 0, to: 0.5, alpha: [1, 0] }, BLINK_L, { param: 'eyeWide', from: 0, to: 1, dy: -1.5 }] },
  { id: 'eye_L_lash_lower', bounds: [811, 252, 36, 8], grid: [4, 4], anim: [{ param: 'exprIndex', from: 0, to: 0.5, alpha: [1, 0] }, BLINK_L, { param: 'eyeSmile', from: 0, to: 1, dy: -2 }] },
  { id: 'eye_closed_L', bounds: [787, 236, 65, 37], grid: [6, 6], animPivot: EXPR_PIVOT, anim: [CLOSED_L] },
  { id: 'nose', bounds: [880, 289, 2, 5], grid: [4, 4], anim: undefined },
  { id: 'sleeve_R', bounds: [1002, 421, 259, 629], grid: [10, 14], anim: undefined },
  { id: 'hand_R', bounds: [1159, 1010, 92, 197], grid: [6, 6], anim: undefined },
  { id: 'cuff_feather_R', bounds: [1150, 981, 116, 85], grid: [6, 6], anim: undefined },
  { id: 'sleeve_L', bounds: [515, 425, 260, 626], grid: [10, 14], anim: undefined },
  { id: 'hand_L', bounds: [525, 1007, 104, 215], grid: [6, 6], anim: undefined },
  { id: 'cuff_feather_L', bounds: [508, 978, 122, 90], grid: [6, 6], anim: undefined },
  { id: 'skirt_bottom', bounds: [560, 1164, 695, 826], grid: [10, 14], anim: undefined },
  { id: 'skirt_inner', bounds: [526, 768, 756, 1334], grid: [10, 14], anim: undefined },
  { id: 'skirt_outer', bounds: [560, 764, 696, 1127], grid: [10, 14], anim: undefined },
  { id: 'wing_R', bounds: [567, 1170, 182, 520], grid: [10, 14], animPivot: [650, 1180],
    anim: [{ param: 'breath', from: 0, to: 1, rot: 2.5 }] },
  { id: 'wing_R_2', bounds: [1022, 1177, 208, 515], grid: [10, 14], animPivot: [1130, 1180],
    anim: [{ param: 'breath', from: 0, to: 1, rot: -2.5 }] },
  { id: 'belt_patch', bounds: [842, 761, 155, 124], grid: [6, 6], anim: undefined },
  { id: 'belt_band', bounds: [772, 682, 247, 145], grid: [6, 6], anim: undefined },
  { id: 'pendant_rope', bounds: [799, 949, 33, 128], grid: [6, 6], anim: undefined },
  { id: 'pendant_chain', bounds: [806, 852, 19, 47], grid: [4, 4], anim: undefined },
  { id: 'pendant_ring', bounds: [788, 894, 54, 58], grid: [4, 4], anim: undefined },
  { id: 'pendant_rope_2', bounds: [797, 760, 42, 100], grid: [6, 6], anim: undefined },
  { id: 'knot_R', bounds: [899, 727, 82, 308], grid: [8, 10], anim: undefined },
  { id: 'belt_layer2', bounds: [947, 978, 34, 123], grid: [6, 6], anim: undefined },
  { id: 'tail_R', bounds: [909, 1021, 62, 201], grid: [6, 6], anim: undefined },
  { id: 'inner_top', bounds: [713, 341, 337, 357], grid: [8, 10], anim: undefined },
  { id: 'robe_body', bounds: [605, 364, 565, 1006], grid: [10, 14], anim: undefined },
  { id: 'brooch', bounds: [794, 482, 83, 70], grid: [4, 4], anim: undefined },
  { id: 'collar_L_2', bounds: [561, 379, 235, 265], grid: [8, 10], anim: undefined },
  { id: 'collar_R_2', bounds: [976, 380, 239, 262], grid: [8, 10], anim: undefined },
  { id: 'side_hair_L', bounds: [736, 81, 114, 588], grid: [8, 10], anim: undefined },
  { id: 'side_hair_R', bounds: [864, 66, 155, 599], grid: [8, 10], anim: undefined },
  { id: 'hair_top', bounds: [706, 34, 344, 276], grid: [8, 10], anim: undefined },
  { id: 'bangs_R', bounds: [832, 66, 158, 280], grid: [6, 6], anim: undefined },
  { id: 'bangs_L', bounds: [662, 45, 208, 303], grid: [6, 6], anim: undefined },
  { id: 'bangs_mid', bounds: [830, 77, 82, 192], grid: [6, 6], anim: undefined },
];

function motionFor(id: string): { pivot: readonly [number, number] } & Partial<LayerSpec> {
  if (HEAD_IDS.has(id)) {
    const amp = HAIR_AMP[id] ?? 0;
    return {
      pivot: HEAD_PIVOT,
      headWeight: id === 'hair_back' ? 0.85 : 1,
      parallax: id === 'hair_back' ? 0.2 : 0.46,
      bodyWeight: 0.5,
      breathWeight: 0.32,
      bendAmp: amp,
      bendFreq: 1.0,
      bendPhase: id.endsWith('_L') ? 1.4 : id.endsWith('_R') ? 0.6 : 0,
    };
  }
  if (id === 'eye_R_iris' || id === 'eye_L_iris') {
    return { pivot: HEAD_PIVOT, headWeight: 1, parallax: 0.44, bodyWeight: 0.5, breathWeight: 0.3, gazeWeight: 3.5 };
  }
  // 高光焊死在眼球上：自身权重清零，只跟随同侧虹膜的基础位移，参数怎么调都不会和眼睛分家
  if (id === 'eye_R_highlight' || id === 'eye_L_highlight') {
    return {
      pivot: HEAD_PIVOT,
      headWeight: 0,
      parallax: 0,
      bodyWeight: 0,
      breathWeight: 0,
      gazeWeight: 0,
      follow: { target: id === 'eye_R_highlight' ? 'eye_R_iris' : 'eye_L_iris', weight: 1 },
    };
  }
  if (id.startsWith('eye_') || id.startsWith('brow_') || id.startsWith('mouth') || id.startsWith('expr_') || id === 'nose') {
    return { pivot: HEAD_PIVOT, headWeight: 1, parallax: 0.42, bodyWeight: 0.5, breathWeight: 0.3 };
  }
  const sway = SWAY_BODY[id] ?? 0;
  const breath = BREATH_BODY[id] ?? 0.42;
  return {
    pivot: BODY_PIVOT,
    // 身体层也给一点视差：头转动时身体会跟着轻微横移，营造 2.5D 纵深，而不是钉死不动。
    parallax: 0.18,
    bodyWeight: 0.8,
    breathWeight: breath,
    bendAmp: sway,
    bendFreq: 0.95,
    bendPhase: id.endsWith('_L') ? 1.5 : 0.5,
  };
}

const EYE_CLIP: Readonly<Record<string, string>> = {
  eye_R_iris: 'eye_R_sclera',
  eye_R_highlight: 'eye_R_sclera',
  eye_L_iris: 'eye_L_sclera',
  eye_L_highlight: 'eye_L_sclera',
};

const LAYERS: readonly LayerSpec[] = PARTS.map((part, zIndex): LayerSpec => ({
  id: part.id,
  zIndex,
  bounds: part.bounds,
  grid: part.grid,
  clipBy: EYE_CLIP[part.id],
  gazeWeight: part.gazeWeight,
  animPivot: part.animPivot,
  ...motionFor(part.id),
  anim: part.anim,
}));

export const AVATAR5_MANIFEST: AvatarManifest = {
  name: '麋鸹（82 层 + 动态眼嘴）',
  canvas: CANVAS,
  layers: LAYERS,
};

export const AVATAR5_SOURCES: LayerSourceMap = Object.fromEntries(
  LAYERS.map((layer) => [layer.id, { kind: 'png', src: `./avatar5/${layer.id}.png` } as const])
);
