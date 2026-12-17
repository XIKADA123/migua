// 图层格式，自研，跟 Live2D 的 rig.json 没关系。
// 一层 = 一张同画布尺寸的透明 PNG（或程序化画出来的）+ 一组运动权重。

import type { ParamId } from '../params';

export type BlendParam = 'blink' | 'mouthOpen';

/** 参数在 [from, to] 里产生的局部变换，没填的通道不动。 */
export interface LayerAnim {
  readonly param: ParamId;
  readonly from: number;
  readonly to: number;
  readonly dx?: number;
  readonly dy?: number;
  /** 到 to 时的缩放，from 处恒为 1 */
  readonly sx?: number;
  readonly sy?: number;
  /** 到 to 时的角度（度） */
  readonly rot?: number;
  /** 填了就以它为中立点、双向对称：参数=center 不变形，往两边走反号 */
  readonly center?: number;
  /** 配 center：false 两侧反向，true 两侧同向同幅（V 形） */
  readonly mirror?: boolean;
  /** 整条规则的方向取反，美术朝向不一致时用 */
  readonly flip?: boolean;
  /** from / to 处的不透明度，多组相乘 */
  readonly alpha?: readonly [number, number];
}

/** 不看参数的手动微调，叠在整体变换上。dx 右正、dy 下正、rot 度、sx/sy 倍率。 */
export interface LayerManual {
  readonly dx?: number;
  readonly dy?: number;
  readonly rot?: number;
  readonly sx?: number;
  readonly sy?: number;
}

/**
 * 关键点微调：同一个部件在参数的几个关键值下各存一份修正，取值之间线性插值。
 * 主要拿来补张嘴时的嘴唇 / 舌头 / 虎牙，免得脱节。
 */
export interface FrameManual {
  readonly param: ParamId;
  readonly frames: Readonly<Record<string, LayerManual>>;
}

/** 一组可以用多个参数，彼此独立、同时生效。 */
export function frameManualSets(
  raw: readonly FrameManual[] | FrameManual | undefined
): readonly FrameManual[] {
  if (!raw) return [];
  if (Array.isArray(raw)) return raw as readonly FrameManual[];
  const single = raw as FrameManual;
  return single?.param && single.frames ? [single] : [];
}

/**
 * 显隐规则：参数落在 [from, to] 里算命中。
 * show=true 是白名单，有白名单就至少命中一条才显示；show=false 命中即隐藏。
 */
export interface VisRule {
  readonly param: ParamId;
  readonly from: number;
  readonly to: number;
  readonly show: boolean;
}

/** 跟随另一层：目标的挪动 / 旋转按 weight 叠到本层。 */
export interface LayerFollow {
  readonly target: string;
  readonly weight: number;
}

export interface LayerSpec {
  readonly id: string;
  /** 绘制顺序，小的先画 */
  readonly zIndex: number;
  /** 整体旋转 / 缩放的支点，画布像素 */
  readonly pivot: readonly [number, number];
  /** anim 的局部支点，缺省同 pivot */
  readonly animPivot?: readonly [number, number];
  /** 只生成这块区域的网格 [x, y, w, h]，缺省整张画布 */
  readonly bounds?: readonly [number, number, number, number];
  /** bodyYaw 的位移权重，缺省跟 parallax 走 */
  readonly bodyWeight?: number;
  /** 剪贴蒙版层 id，被裁层得跟蒙版用同一套整体变换 */
  readonly clipBy?: string;
  /** 头部旋转对本层的影响 0..1 */
  readonly headWeight?: number;
  /** 视差位移 0..1，越靠前的层给得越大 */
  readonly parallax?: number;
  /** 视线位移权重，px / 每 1.0 视线量 */
  readonly gazeWeight?: number;
  /** sway 弯曲幅度，px */
  readonly bendAmp?: number;
  readonly bendFreq?: number;
  readonly bendPhase?: number;
  /** breath 的上下浮动 0..1 */
  readonly breathWeight?: number;
  /** 抬眉位移，px（正数向上） */
  readonly raiseWeight?: number;
  /** 微笑位移，px（正数向上） */
  readonly smileWeight?: number;
  /** 网格细分数 [cols, rows]，要弯就得行数够 */
  readonly grid?: readonly [number, number];
  /** 和同组另一层做 alpha 交叉：base 在参数 0 时显示，alt 在 1 时显示 */
  readonly blend?: { readonly param: BlendParam; readonly mode: 'base' | 'alt' };
  /** 声明式局部变形，按数组顺序叠 */
  readonly anim?: readonly LayerAnim[];
  /** 不看参数的手动微调 */
  readonly manual?: LayerManual;
  /** 按参数存的逐帧修正，跟 manual 叠加，可以挂多组 */
  readonly frameManual?: readonly FrameManual[] | FrameManual;
  /** 手动隐藏，优先级最高 */
  readonly hidden?: boolean;
  /** 显隐规则，白名单黑名单可组合 */
  readonly vis?: readonly VisRule[];
  /** 跟随另一层的整体挪动 / 旋转 */
  readonly follow?: LayerFollow;
}

export interface AvatarManifest {
  readonly name: string;
  readonly canvas: { readonly width: number; readonly height: number };
  readonly layers: readonly LayerSpec[];
}

export type LayerSource =
  /** 程序化占位美术，离屏 canvas 上现画 */
  | { readonly kind: 'builtin'; readonly draw: string }
  /** 真实素材：一张跟画布同尺寸的透明 PNG */
  | { readonly kind: 'png'; readonly src: string };

/** 图层 id -> 素材来源。 */
export type LayerSourceMap = Record<string, LayerSource>;
