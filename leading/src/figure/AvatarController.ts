import {
  clampParam,
  createDefaultParams,
  easeInOutCubic,
  EXPRESSION_PRESETS,
  type ExpressionPreset,
  type ParamId,
  type ParamValues,
} from './params';
import { AVATAR_MANIFEST, LAYER_SOURCES } from './avatar/manifest';
import { AvatarRenderer } from './avatar/renderer';
import { drawBuiltinLayer } from './avatar/proceduralArt';
import type { AvatarManifest, LayerAnim, LayerSourceMap, LayerSpec } from './avatar/types';

export interface AvatarControllerOptions {
  /** 必填：承载角色的 canvas */
  readonly canvas: HTMLCanvasElement;
  readonly manifest?: AvatarManifest;
  readonly sources?: LayerSourceMap;
  /** 挂载后是否立即开始渲染，默认 true */
  readonly autoStart?: boolean;
  /** 初始是否开启鼠标跟随，默认 true */
  readonly mouseFollow?: boolean;
  /** 初始是否开启 idle 微动，默认 true */
  readonly idle?: boolean;
  /** 是否允许自动眨眼，默认 true */
  readonly autoBlink?: boolean;
}

/** 可插入的运动后处理（例如弹簧物理、口型同步），在 idle 之后、渲染之前执行。 */
export type MotionHook = (params: ParamValues, dtSeconds: number) => void;

/** 一份可存可读的表情 / 动作快照，除了参数还带当时的图层覆盖。 */
export interface PresetData {
  readonly name: string;
  /** 用户层参数（默认值 + setParam 的结果） */
  readonly base: ParamValues;
  /** 当时被用户锁定（override）的参数；还原后只有这些保持冻结，其余交还给 idle 驱动 */
  readonly overrides: readonly ParamId[];
  /** 工作台里对各图层的运行时覆盖 */
  readonly layerOverrides: Readonly<Record<string, Partial<LayerSpec>>>;
  readonly savedAt: number;
}

// 跟框架无关的角色控制器，只碰一个 canvas 和 rAF，不依赖 Vue / React。
// 每帧的叠加顺序固定：默认值 → 表情插值 → 手动 setParam → idle → 视线 → 运动钩子 → 渲染。
// 越靠后越"临时"，所以后面的不覆盖前面的；手动设过的参数会被锁住（override），idle 只做加法。
export class AvatarController {
  private readonly options: AvatarControllerOptions;
  private readonly manifest: AvatarManifest;
  private readonly sources: LayerSourceMap;

  private renderer: AvatarRenderer | null = null;
  /** mount 完成前收到的缩放系数先缓存，渲染器创建后立即应用 */
  private pendingRenderScale = 1;
  /** mount 前设置的视线倍率 / 放大反算先缓存，渲染器创建后立即应用 */
  private gazeGain = 1;
  private gazeZoomCompensate = false;
  private rafId = 0;
  private running = false;
  private destroyed = false;
  private lastTime = 0;
  private time = 0;

  /** 用户层的参数（默认值 + setParam 的结果） */
  private readonly base: ParamValues = createDefaultParams();
  /** 被 setParam 显式设过的参数，表情切换不会覆盖它们 */
  private readonly overrides = new Set<ParamId>();
  /** 上层调用方读到的最终参数快照 */
  private readonly composed: ParamValues = createDefaultParams();

  private presetFrom: Partial<ParamValues> = {};
  private presetTo: Partial<ParamValues> = {};
  private presetProgress = 1;
  private presetDuration = 0.35;

  private gazeX = 0;
  private gazeY = 0;
  private targetX = 0;
  private targetY = 0;
  /** 视线中心（画布归一化 0~1），默认画布正中 */
  private gazeCenterX = 0.5;
  private gazeCenterY = 0.5;
  private mouseFollow: boolean;
  private idleEnabled: boolean;
  private autoBlinkEnabled: boolean;

  private blinkPhase = -1;
  private blinkTimer = 2.4;

  private pointerX = Number.NaN;
  private pointerY = Number.NaN;
  private motionHook: MotionHook | null = null;

  constructor(options: AvatarControllerOptions) {
    this.options = options;
    this.manifest = options.manifest ?? AVATAR_MANIFEST;
    this.sources = options.sources ?? LAYER_SOURCES;
    this.mouseFollow = options.mouseFollow ?? true;
    this.idleEnabled = options.idle ?? true;
    this.autoBlinkEnabled = options.autoBlink ?? true;
  }

  /** 构建纹理 + 渲染器，然后按需启动循环 */
  async mount(): Promise<void> {
    if (this.destroyed) throw new Error('控制器已销毁');
    if (this.renderer) return;

    const { width, height } = this.manifest.canvas;
    const textures = new Map<string, TexImageSource>();

    const entries = await Promise.all(
      this.manifest.layers.map(async (layer) => {
        const source = this.sources[layer.id];
        if (!source) {
          console.warn(`[avatar] 图层没有配置素材来源，已跳过: ${layer.id}`);
          return null;
        }
        if (source.kind === 'builtin') {
          return [layer.id, drawBuiltinLayer(source.draw, width, height)] as const;
        }
        // 素材缺失（如待生成的动态嘴巴）不致命：跳过，放入 PNG 刷新即可。
        const img = await loadImage(source.src).catch((err: unknown) => {
          console.warn(`[avatar] 素材加载失败，已跳过: ${layer.id}`, err);
          return null;
        });
        return img ? ([layer.id, img] as const) : null;
      })
    );
    for (const entry of entries) {
      if (entry) textures.set(entry[0], entry[1]);
    }

    // 先建一个空渲染器，再分批灌纹理：82 层一次性上传会把主线程按住几百毫秒，
    // 分批之间让一帧，加载时金粒才跑得动，进页面不会先僵一下。
    this.renderer = new AvatarRenderer(this.options.canvas, this.manifest, new Map());
    // 应用 mount 前可能已经设置的缩放系数（放大查看保持清晰）
    this.renderer.setRenderScale(this.pendingRenderScale);
    this.renderer.setGazeGain(this.gazeGain);
    this.renderer.setGazeZoomCompensate(this.gazeZoomCompensate);
    // 按 zIndex 顺序分批上传，每批让出一帧；还没上传的层这一帧就是不画
    const ordered = [...this.manifest.layers].sort((a, b) => a.zIndex - b.zIndex);
    for (let index = 0; index < ordered.length; index += 3) {
      if (this.destroyed) return;
      const batch = new Map<string, TexImageSource>();
      for (const spec of ordered.slice(index, index + 3)) {
        const source = textures.get(spec.id);
        if (source) batch.set(spec.id, source);
      }
      this.renderer.addTextures(batch);
      await nextFrame();
    }
    // 画布比例必须和素材一致，否则会被拉伸
    this.options.canvas.style.aspectRatio = `${this.manifest.canvas.width} / ${this.manifest.canvas.height}`;
    this.options.canvas.addEventListener('pointerleave', this.handlePointerLeave);
    window.addEventListener('pointermove', this.handlePointerMove, { passive: true });

    if (this.options.autoStart ?? true) this.start();
  }

  start(): void {
    if (this.running || this.destroyed) return;
    this.running = true;
    this.lastTime = performance.now();
    this.rafId = requestAnimationFrame(this.tick);
  }

  stop(): void {
    this.running = false;
    if (this.rafId) cancelAnimationFrame(this.rafId);
    this.rafId = 0;
  }

  /** 显示缩放，跟 CSS transform: scale 对齐；放大时渲染器同步加后备缓冲，画面不糊。 */
  setRenderScale(scale: number): void {
    this.pendingRenderScale = scale;
    this.renderer?.setRenderScale(scale);
  }

  /** 视线位移全局倍率（0=不跟视线，1=按各层视线权重）。 */
  setGazeGain(gain: number): void {
    this.gazeGain = Math.max(0, gain);
    this.renderer?.setGazeGain(this.gazeGain);
  }

  /** 放大预览时是否反算视线位移，让屏幕上的位移看起来恒定。 */
  setGazeZoomCompensate(on: boolean): void {
    this.gazeZoomCompensate = on;
    this.renderer?.setGazeZoomCompensate(on);
  }

  getGazeGain(): number {
    return this.gazeGain;
  }

  /** 视线中心：画布归一化坐标（0~1），鼠标落在这个点上时角色算"看向正前方"。 */
  setGazeCenter(x: number, y: number): void {
    this.gazeCenterX = Math.min(1, Math.max(0, x));
    this.gazeCenterY = Math.min(1, Math.max(0, y));
  }

  getGazeCenter(): { x: number; y: number } {
    return { x: this.gazeCenterX, y: this.gazeCenterY };
  }

  isGazeZoomCompensated(): boolean {
    return this.gazeZoomCompensate;
  }

  /** 鼠标跟随开关。关掉后视线改为缓慢漂移，角色仍然"活着"。 */
  setMouseFollow(enabled: boolean): void {
    this.mouseFollow = enabled;
    if (!enabled) {
      this.targetX = 0;
      this.targetY = 0;
    }
  }

  /** idle 层开关：呼吸、发丝摆动、自动眨眼、视线漂移都归它管。 */
  setIdle(enabled: boolean): void {
    this.idleEnabled = enabled;
    if (!enabled) this.blinkPhase = -1;
  }

  setAutoBlink(enabled: boolean): void {
    this.autoBlinkEnabled = enabled;
    if (!enabled) this.blinkPhase = -1;
  }

  /** 按参数名设值。会被标记为 override，表情切换不会覆盖它。 */
  setParam(id: ParamId, value: number): void {
    this.base[id] = clampParam(id, value);
    this.overrides.add(id);
  }

  setParams(values: Partial<ParamValues>): void {
    for (const [id, value] of Object.entries(values)) {
      if (value === undefined) continue;
      this.setParam(id as ParamId, value);
    }
  }

  /** 清掉 override，把参数交还给表情/idle 控制。 */
  clearOverrides(id?: ParamId): void {
    if (id) this.overrides.delete(id);
    else this.overrides.clear();
  }

  /** 该参数是否被手动锁定（锁定后 idle / 鼠标 / 表情都不再驱动它）。 */
  isOverridden(id: ParamId): boolean {
    return this.overrides.has(id);
  }

  /** 当前被锁定的全部参数。 */
  getOverriddenIds(): readonly ParamId[] {
    return [...this.overrides];
  }

  /** 套用内置表情预设，默认 0.35s 插值过渡。 */
  applyExpression(id: string, transitionSeconds = 0.35): void {
    const preset = EXPRESSION_PRESETS.find((p) => p.id === id);
    if (!preset) throw new Error(`未知表情: ${id}`);
    this.presetFrom = this.currentPresetValues();
    this.presetTo = preset.params;
    this.presetProgress = transitionSeconds <= 0 ? 1 : 0;
    this.presetDuration = transitionSeconds;
  }

  getExpressions(): readonly ExpressionPreset[] {
    return EXPRESSION_PRESETS;
  }

  // ---- 全量工作台：图层级运行时可调 ----

  /** 所有图层（按渲染顺序，含尚未加载素材的层）。 */
  getLayerList(): readonly { id: string; zIndex: number }[] {
    return [...this.manifest.layers]
      .sort((a, b) => a.zIndex - b.zIndex)
      .map((l) => ({ id: l.id, zIndex: l.zIndex }));
  }

  /** 画布像素尺寸（工作台画锚点、算边界时需要）。 */
  getCanvasSize(): { readonly width: number; readonly height: number } {
    return this.manifest.canvas;
  }

  /** 某层叠加运行时覆盖后的有效 spec；mount 前返回 manifest 原始值。 */
  getEffectiveLayer(id: string): LayerSpec | undefined {
    return this.renderer?.getEffectiveLayer(id) ?? this.manifest.layers.find((l) => l.id === id);
  }

  /** 改某层的字段（运动权重 / 支点 / 动画规则等），立即生效。 */
  setLayerPatch(id: string, patch: Partial<LayerSpec>): void {
    this.renderer?.setLayerOverride(id, patch);
  }

  /** 替换某层的动画规则数组。 */
  setLayerAnim(id: string, anim: readonly LayerAnim[]): void {
    this.renderer?.setLayerOverride(id, { anim });
  }

  /** 重置某层的全部运行时覆盖。 */
  resetLayer(id: string): void {
    this.renderer?.resetLayerOverride(id);
  }

  /** 这层是否有运行时调整（工作台改过的权重 / 动画 / 微调等）。 */
  hasLayerOverride(id: string): boolean {
    return this.renderer?.hasLayerOverride(id) ?? false;
  }

  resetAllLayers(): void {
    this.renderer?.resetAllLayerOverrides();
  }

  /** 工作台撤销：取当前图层覆盖的深拷贝快照（anim / frameManual 等嵌套数据都独立一份）。 */
  snapshotLayerOverrides(): Record<string, Partial<LayerSpec>> {
    const out: Record<string, Partial<LayerSpec>> = {};
    for (const [id, patch] of this.renderer?.getLayerOverrideEntries() ?? []) {
      out[id] = structuredClone(patch);
    }
    return out;
  }

  /** 工作台撤销 / 重做：用快照整体替换图层覆盖。 */
  restoreLayerOverrides(snapshot: Readonly<Record<string, Partial<LayerSpec>>>): void {
    this.renderer?.setLayerOverrides(snapshot);
  }

  /** 把当前表情/动作（参数 + 图层覆盖）导出为可持久化的预设。 */
  exportState(name: string): PresetData {
    const layerOverrides: Record<string, Partial<LayerSpec>> = {};
    for (const [id, patch] of this.renderer?.getLayerOverrideEntries() ?? []) {
      layerOverrides[id] = patch;
    }
    return {
      name,
      base: { ...this.base },
      overrides: [...this.overrides],
      layerOverrides,
      savedAt: Date.now(),
    };
  }

  /** 应用预设：先回默认参数与图层，再写入保存值；只冻结当时锁定的参数。 */
  applyPreset(data: PresetData): void {
    const defaults = createDefaultParams();
    for (const key of Object.keys(this.base) as ParamId[]) {
      this.base[key] = data.base[key] ?? defaults[key];
    }
    this.overrides.clear();
    for (const id of data.overrides) this.overrides.add(id);
    this.resetAllLayers();
    this.renderer?.setLayerOverrides(data.layerOverrides);
  }

  /** 当前这一帧真正送进渲染器的参数（只读快照）。 */
  getParams(): Readonly<ParamValues> {
    return this.composed;
  }

  /** 插入运动后处理，例如自研弹簧物理或口型同步。 */
  setMotionHook(hook: MotionHook | null): void {
    this.motionHook = hook;
  }

  destroy(): void {
    if (this.destroyed) return;
    this.destroyed = true;
    this.stop();
    window.removeEventListener('pointermove', this.handlePointerMove);
    this.options.canvas.removeEventListener('pointerleave', this.handlePointerLeave);
    this.renderer?.dispose();
    this.renderer = null;
  }

  // ---------------------------------------------------------------- internals

  private readonly handlePointerMove = (event: PointerEvent): void => {
    this.pointerX = event.clientX;
    this.pointerY = event.clientY;
  };

  private readonly handlePointerLeave = (): void => {
    this.targetX = 0;
    this.targetY = 0;
  };

  private currentPresetValues(): Partial<ParamValues> {
    const out: Partial<ParamValues> = {};
    for (const id of Object.keys(this.presetTo) as ParamId[]) {
      out[id] = this.presetFrom[id] ?? this.presetTo[id];
    }
    return out;
  }

  private readonly tick = (now: number): void => {
    if (!this.running) return;
    const dt = Math.min(0.05, Math.max(0.001, (now - this.lastTime) / 1000));
    this.lastTime = now;
    this.time += dt;

    this.updateGazeTarget(dt);
    this.compose(dt);

    if (this.motionHook) {
      this.motionHook(this.composed, dt);
      for (const id of Object.keys(this.composed) as ParamId[]) {
        this.composed[id] = clampParam(id, this.composed[id]);
      }
    }

    this.renderer?.render(this.composed, dt);
    this.rafId = requestAnimationFrame(this.tick);
  };

  private updateGazeTarget(dt: number): void {
    if (this.mouseFollow && Number.isFinite(this.pointerX)) {
      const rect = this.options.canvas.getBoundingClientRect();
      if (rect.width > 0 && rect.height > 0) {
        const u = (this.pointerX - rect.left) / rect.width;
        const v = (this.pointerY - rect.top) / rect.height;
        // 以「视线中心」为 0 点换算：鼠标在中心时不偏头
        const nx = (u - this.gazeCenterX) * 2;
        const ny = (v - this.gazeCenterY) * 2;
        this.targetX = clampParam('gazeX', nx * 1.15);
        // 屏幕 y 向下为正，参数 y 向上为正
        this.targetY = clampParam('gazeY', -ny * 1.15);
      }
    }
    // 一阶低通：无论目标怎么跳，眼睛都是"滑"过去的
    const lambda = 9;
    const k = 1 - Math.exp(-lambda * dt);
    this.gazeX += (this.targetX - this.gazeX) * k;
    this.gazeY += (this.targetY - this.gazeY) * k;
  }

  private compose(dt: number): void {
    const out = this.composed;
    for (const key of Object.keys(this.base) as ParamId[]) out[key] = this.base[key];

    // 1) 表情插值
    if (this.presetProgress < 1) {
      this.presetProgress = Math.min(
        1,
        this.presetProgress + dt / Math.max(0.001, this.presetDuration)
      );
      const k = easeInOutCubic(this.presetProgress);
      for (const id of Object.keys(this.presetTo) as ParamId[]) {
        const from = this.presetFrom[id] ?? this.base[id];
        const to = this.presetTo[id] ?? from;
        out[id] = from + (to - from) * k;
      }
    } else {
      for (const id of Object.keys(this.presetTo) as ParamId[]) {
        if (this.overrides.has(id)) continue;
        out[id] = this.presetTo[id] ?? out[id];
      }
    }

    // 2) 用户手动覆盖
    for (const id of this.overrides) out[id] = this.base[id];

    // 3) idle 层：呼吸 / 摆动 / 眨眼 / 视线漂移
    const t = this.time;
    if (this.idleEnabled) {
      if (!this.overrides.has('breath')) {
        out.breath = clampParam('breath', 0.5 + 0.5 * Math.sin(t * 1.55));
      }
      // 发丝 / 衣摆的弯曲摆动：叠加多频正弦，幅度拉到接近满幅，大画布上才看得清。
      // 手动拖过 sway 滑块时不接管。
      if (!this.overrides.has('sway')) {
        out.sway = clampParam(
          'sway',
          0.75 * Math.sin(t * 0.83) + 0.45 * Math.sin(t * 1.71 + 1.2) + 0.2 * Math.sin(t * 3.1 + 0.4)
        );
      }
      this.updateBlink(dt, out);

      // 身体随呼吸轻轻左右侧摆（没有手动覆盖时才接管），让全身都"活"起来。
      if (!this.overrides.has('bodyYaw')) {
        out.bodyYaw = clampParam('bodyYaw', 3.5 * Math.sin(t * 0.7) + 1.2 * Math.sin(t * 1.9 + 0.5));
      }

      const driftX = 0.18 * Math.sin(t * 0.47);
      const driftY = 0.12 * Math.sin(t * 0.61 + 2.0);
      if (!this.overrides.has('gazeX')) out.gazeX = clampParam('gazeX', this.gazeX + driftX * 0.25);
      if (!this.overrides.has('gazeY')) out.gazeY = clampParam('gazeY', this.gazeY + driftY * 0.25);
    } else {
      if (!this.overrides.has('sway')) out.sway = 0;
      if (!this.overrides.has('gazeX')) out.gazeX = this.gazeX;
      if (!this.overrides.has('gazeY')) out.gazeY = this.gazeY;
    }

    // 4) 组合参数：总闭眼量驱动左右眼，O/U 取较强的一路作为圆唇量
    out.blinkL = clampParam('blinkL', Math.max(out.blink, out.blinkL));
    out.blinkR = clampParam('blinkR', Math.max(out.blink, out.blinkR));
    out.mouthPout = clampParam(
      'mouthPout',
      Math.max(out.mouthPout, out.mouthFunnel, out.mouthPucker)
    );

    // 5) 视线带动一点点头部，避免"只有眼珠在动"的诡异感
    const yawTarget = out.headYaw + this.gazeX * 7;
    const pitchTarget = out.headPitch - this.gazeY * 4.5;
    out.headYaw = clampParam('headYaw', yawTarget);
    out.headPitch = clampParam('headPitch', pitchTarget);
  }

  private updateBlink(dt: number, out: ParamValues): void {
    if (!this.autoBlinkEnabled) return;
    if (this.blinkPhase >= 0) {
      this.blinkPhase += dt / 0.11;
      const b = this.blinkPhase < 1 ? this.blinkPhase : Math.max(0, 2 - this.blinkPhase);
      out.blink = clampParam('blink', Math.max(out.blink, b));
      if (this.blinkPhase >= 2) {
        this.blinkPhase = -1;
        this.blinkTimer = 2.2 + Math.random() * 3.2;
      }
      return;
    }
    this.blinkTimer -= dt;
    if (this.blinkTimer <= 0) this.blinkPhase = 0;
  }
}

/** 让出一帧：分批上传纹理时给主线程和加载粒子留一口气 */
function nextFrame(): Promise<void> {
  return new Promise((resolve) => {
    requestAnimationFrame(() => resolve());
  });
}

function loadImage(url: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.crossOrigin = 'anonymous';
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error(`图片加载失败: ${url}`));
    img.src = url;
  });
}
