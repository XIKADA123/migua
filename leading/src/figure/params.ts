// 参数系统：角色所有“动”都是扁平数值参数，表情 / 视线 / idle 各自算完再叠，
// 渲染器只认参数，不认识鼠标和表情这些业务。

export type ParamId =
  | 'gazeX'
  | 'gazeY'
  | 'headYaw'
  | 'headPitch'
  | 'headRoll'
  | 'bodyYaw'
  | 'blink'
  | 'blinkL'
  | 'blinkR'
  | 'eyeSmile'
  | 'eyeWide'
  | 'starry'
  | 'mouthOpen'
  | 'mouthForm'
  | 'mouthFunnel'
  | 'mouthPucker'
  | 'mouthPout'
  | 'mouthX'
  | 'breath'
  | 'sway'
  | 'browRaise'
  | 'browAngle'
  | 'browForm'
  | 'smile'
  /** 眼表情帧索引：0喜 1怒 2哀 3惊 4困 5羞 6闭眼（离散，跨整数时淡入淡出） */
  | 'exprIndex'
  /** 口型帧索引：0A 1E 2I 3O 4U（离散，跨整数时淡入淡出） */
  | 'mouthShape';

export interface ParamSpec {
  readonly id: ParamId;
  readonly label: string;
  readonly min: number;
  readonly max: number;
  readonly default: number;
  /** 面板上的步进，仅用于 UI */
  readonly step: number;
  /** 一句话说明：这个参数控制什么、怎么影响角色 */
  readonly desc: string;
}

export const PARAM_SPECS: readonly ParamSpec[] = [
  { id: 'gazeX', label: '视线 X', min: -1, max: 1, default: 0, step: 0.01, desc: '眼睛/头跟随鼠标左右看：-1 最左、1 最右、0 居中。' },
  { id: 'gazeY', label: '视线 Y', min: -1, max: 1, default: 0, step: 0.01, desc: '眼睛/头跟随鼠标上下看：-1 最上、1 最下、0 居中。' },
  { id: 'headYaw', label: '头部左右转', min: -30, max: 30, default: 0, step: 0.5, desc: '头左右转动（度），正=向右、负=向左。' },
  { id: 'headPitch', label: '头部俯仰', min: -30, max: 30, default: 0, step: 0.5, desc: '头低头/抬头（度），正=低头、负=抬头。' },
  { id: 'headRoll', label: '头部倾斜', min: -30, max: 30, default: 0, step: 0.5, desc: '头左右歪（度），正=向右歪、负=向左歪。' },
  { id: 'bodyYaw', label: '身体侧移', min: -15, max: 15, default: 0, step: 0.5, desc: '身体左右侧移/转身（度），正=向右。' },
  { id: 'blink', label: '双眼闭眼', min: 0, max: 1, default: 0, step: 0.01, desc: '双眼同时闭合：0 全睁、1 全闭。' },
  { id: 'blinkL', label: '左眼闭眼', min: 0, max: 1, default: 0, step: 0.01, desc: '左眼闭合：0 睁、1 闭（可单眼 wink）。' },
  { id: 'blinkR', label: '右眼闭眼', min: 0, max: 1, default: 0, step: 0.01, desc: '右眼闭合：0 睁、1 闭。' },
  { id: 'eyeSmile', label: '笑眼', min: 0, max: 1, default: 0, step: 0.01, desc: '眼睛笑成弯月的程度，越大越弯。' },
  { id: 'eyeWide', label: '瞪眼', min: 0, max: 1, default: 0, step: 0.01, desc: '眼睛睁大的程度，越大越瞪。' },
  { id: 'starry', label: '星星眼', min: 0, max: 1, default: 0, step: 0.01, desc: '眼中星星高光的强度，越大越亮。' },
  { id: 'mouthOpen', label: '张嘴', min: 0, max: 1, default: 0, step: 0.01, desc: '嘴张开程度：0 全闭、1 全开。舌头/口腔常靠它控制显隐。' },
  { id: 'mouthForm', label: '嘴角弧度', min: -1, max: 1, default: 0.25, step: 0.01, desc: '嘴角上扬/下撇：正=微笑、负=撇嘴。' },
  { id: 'mouthFunnel', label: '圆唇 O', min: 0, max: 1, default: 0, step: 0.01, desc: '嘴变圆（O 形）的程度。' },
  { id: 'mouthPucker', label: '嘟嘴 U', min: 0, max: 1, default: 0, step: 0.01, desc: '嘟嘴（U 形）的程度。' },
  { id: 'mouthPout', label: '圆唇混合', min: 0, max: 1, default: 0, step: 0.01, desc: '圆唇/嘟嘴的混合形变。' },
  { id: 'mouthX', label: '歪嘴', min: -1, max: 1, default: 0, step: 0.01, desc: '嘴向一侧歪：正/负分别控制左右。' },
  { id: 'breath', label: '呼吸', min: 0, max: 1, default: 0.5, step: 0.01, desc: '呼吸节奏，自动循环，驱动身体/衣服轻微起伏（幅度看各层呼吸权重）。' },
  { id: 'sway', label: '发丝摆动', min: -1, max: 1, default: 0, step: 0.01, desc: '发丝/布料飘动强度，自动来回摆（幅度看各层弯曲幅度）。' },
  { id: 'browRaise', label: '抬眉', min: -1, max: 1, default: 0, step: 0.01, desc: '眉毛上抬/下压：正=抬、负=压。' },
  { id: 'browAngle', label: '眉毛倾角', min: -1, max: 1, default: 0, step: 0.01, desc: '眉毛倾斜：正=倒竖（怒）、负=八字（哀）。' },
  { id: 'browForm', label: '眉毛弯曲', min: -1, max: 1, default: 0, step: 0.01, desc: '眉毛弯曲的程度。' },
  { id: 'smile', label: '微笑', min: 0, max: 1, default: 0, step: 0.01, desc: '整体微笑程度，带动设了「微笑位移」的层。' },
  { id: 'exprIndex', label: '眼表情帧', min: 0, max: 6, default: 0, step: 1, desc: '切换整帧眼表情：0 平静(可动)/1 怒/2 哀/3 惊/4 困/5 羞/6 闭眼。' },
  { id: 'mouthShape', label: '口型帧', min: 0, max: 6, default: 2, step: 1, desc: '切换口型：0 A(啊)/1 E(诶)/2 I(一)/3 O(哦)/4 U(呜)/5 吐舌/6 动态嘴（只有它可以张嘴）。' },
];

export type ParamValues = Record<ParamId, number>;

export const PARAM_IDS: readonly ParamId[] = PARAM_SPECS.map((s) => s.id);

const SPEC_BY_ID: ReadonlyMap<ParamId, ParamSpec> = new Map(PARAM_SPECS.map((s) => [s.id, s]));

export function paramSpec(id: ParamId): ParamSpec {
  const spec = SPEC_BY_ID.get(id);
  if (!spec) throw new Error(`Unknown param: ${id}`);
  return spec;
}

/** 把任意数值夹回该参数的定义区间，防止表达式/鼠标算出越界值。 */
export function clampParam(id: ParamId, value: number): number {
  const spec = paramSpec(id);
  if (!Number.isFinite(value)) return spec.default;
  return Math.min(spec.max, Math.max(spec.min, value));
}

export function createDefaultParams(): ParamValues {
  const out = {} as ParamValues;
  for (const spec of PARAM_SPECS) out[spec.id] = spec.default;
  return out;
}

/** 平滑插值用的缓动，t ∈ [0,1] */
export function easeInOutCubic(t: number): number {
  return t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
}

export interface ExpressionPreset {
  readonly id: string;
  readonly label: string;
  readonly params: Partial<ParamValues>;
}

const NEUTRAL_EXPRESSION: Partial<ParamValues> = {
  browRaise: 0,
  browAngle: 0,
  browForm: 0,
  smile: 0,
  mouthOpen: 0,
  mouthForm: 0.25,
  mouthFunnel: 0,
  mouthPucker: 0,
  mouthPout: 0,
  mouthX: 0,
  blink: 0,
  blinkL: 0,
  blinkR: 0,
  eyeSmile: 0,
  eyeWide: 0,
  starry: 0,
  headRoll: 0,
  headPitch: 0,
  exprIndex: 0,
  mouthShape: 2,
};

/** 表情只是参数目标值；数值参照素材包内 exp3.json 的 Add 偏移换算。 */
export const EXPRESSION_PRESETS: readonly ExpressionPreset[] = [
  { id: 'neutral', label: '平静', params: NEUTRAL_EXPRESSION },
  {
    id: 'happy',
    label: '开心',
    params: {
      ...NEUTRAL_EXPRESSION,
      blink: 0.06,
      eyeSmile: 0.72,
      starry: 0.35,
      browRaise: 0.45,
      browAngle: 0.22,
      browForm: 0.35,
      mouthOpen: 0.86,
      mouthForm: 1,
      mouthFunnel: 0.1,
      exprIndex: 0,
      mouthShape: 0,
    },
  },
  {
    id: 'anger',
    label: '怒',
    params: {
      ...NEUTRAL_EXPRESSION,
      blink: 0.1,
      browRaise: -0.2,
      browAngle: -0.6,
      browForm: -0.4,
      exprIndex: 1,
      mouthShape: 3,
    },
  },
  {
    id: 'sad',
    label: '哀',
    params: {
      ...NEUTRAL_EXPRESSION,
      blink: 0.16,
      browRaise: 0.3,
      browAngle: 0.6,
      browForm: 0.3,
      headPitch: -4,
      exprIndex: 2,
      mouthShape: 2,
    },
  },
  {
    id: 'focused',
    label: '专注',
    params: {
      ...NEUTRAL_EXPRESSION,
      blink: 0.18,
      browRaise: -0.35,
      browAngle: -0.45,
      browForm: -0.35,
      mouthForm: -0.38,
      mouthPucker: 0.18,
      exprIndex: 1,
      mouthShape: 2,
    },
  },
  {
    id: 'amused',
    label: '俏皮眨眼',
    params: {
      ...NEUTRAL_EXPRESSION,
      blinkL: 1,
      eyeWide: 0.02,
      eyeSmile: 0.7,
      starry: 0.25,
      browRaise: 0.35,
      browAngle: 0.25,
      browForm: 0.3,
      mouthOpen: 0.52,
      mouthForm: 0.92,
      mouthX: 0.45,
      exprIndex: 0,
      mouthShape: 4,
    },
  },
  {
    id: 'sleepy',
    label: '困倦',
    params: {
      ...NEUTRAL_EXPRESSION,
      blink: 1,
      eyeSmile: 0.12,
      browRaise: -0.28,
      browAngle: 0.45,
      browForm: -0.15,
      mouthOpen: 0.24,
      mouthForm: -0.22,
      mouthFunnel: 0.55,
      mouthPucker: 0.35,
      headPitch: -3,
      exprIndex: 4,
      mouthShape: 3,
    },
  },
  {
    id: 'shy',
    label: '害羞嘟嘴',
    params: {
      ...NEUTRAL_EXPRESSION,
      blink: 0.08,
      eyeSmile: 0.25,
      browRaise: 0.2,
      browAngle: 0.55,
      browForm: 0.4,
      mouthOpen: 0.18,
      mouthForm: -0.5,
      mouthFunnel: 0.4,
      mouthPucker: 0.95,
      mouthX: -0.25,
      exprIndex: 5,
      mouthShape: 4,
    },
  },
  {
    id: 'surprised',
    label: '星芒惊喜',
    params: {
      ...NEUTRAL_EXPRESSION,
      eyeWide: 0.22,
      eyeSmile: 0.15,
      starry: 1,
      browRaise: 0.9,
      browAngle: 0.35,
      browForm: 0.65,
      mouthOpen: 0.82,
      mouthForm: -0.25,
      mouthFunnel: 0.92,
      mouthPucker: 0.45,
      exprIndex: 3,
      mouthShape: 0,
    },
  },
  {
    id: 'smug',
    label: '得意坏笑',
    params: {
      ...NEUTRAL_EXPRESSION,
      blinkL: 0.28,
      blinkR: 0.34,
      eyeSmile: 0.45,
      browRaise: 0.05,
      browAngle: -0.25,
      mouthForm: 0.85,
      mouthX: 0.72,
      exprIndex: 5,
      mouthShape: 1,
    },
  },
];

export function findExpression(id: string): ExpressionPreset {
  const found = EXPRESSION_PRESETS.find((e) => e.id === id);
  if (!found) throw new Error(`Unknown expression: ${id}`);
  return found;
}

/** 下拉选项：离散参数的可选值。 */
export interface ParamOption {
  readonly value: number;
  readonly label: string;
}

/**
 * 眼睛选择（exprIndex）。
 * 0 = 平静（拆解件，可视线跟随 / 挑眉 / 眨眼），1~5 = 整帧眼表情，6 = 闭眼。
 */
export const EYE_OPTIONS: readonly ParamOption[] = [
  { value: 0, label: '平静（可动）' },
  { value: 1, label: '怒' },
  { value: 2, label: '哀' },
  { value: 3, label: '惊' },
  { value: 4, label: '困' },
  { value: 5, label: '羞' },
  { value: 6, label: '闭眼' },
];

/** 嘴型选择（mouthShape）：A / E / I / O / U 五帧 + 吐舌帧 + 动态嘴。 */
export const MOUTH_OPTIONS: readonly ParamOption[] = [
  { value: 0, label: 'A（啊）' },
  { value: 1, label: 'E（诶）' },
  { value: 2, label: 'I（一）' },
  { value: 3, label: 'O（哦）' },
  { value: 4, label: 'U（呜）' },
  { value: 5, label: '吐舌' },
  { value: 6, label: '动态嘴（可张嘴）' },
];

/** 数值滑块分组，UI 按这个顺序渲染。 */
export const SLIDER_GROUPS: readonly { readonly title: string; readonly params: readonly ParamId[] }[] = [
  { title: '头部与身体', params: ['headYaw', 'headPitch', 'headRoll', 'bodyYaw'] },
  { title: '视线', params: ['gazeX', 'gazeY'] },
  { title: '眼部', params: ['blink', 'blinkL', 'blinkR', 'eyeSmile', 'eyeWide', 'starry'] },
  { title: '眉部', params: ['browRaise', 'browAngle', 'browForm'] },
  { title: '嘴部', params: ['mouthOpen', 'mouthForm', 'mouthFunnel', 'mouthPucker', 'mouthPout', 'mouthX'] },
  { title: '呼吸与摆动', params: ['breath', 'sway', 'smile'] },
];
