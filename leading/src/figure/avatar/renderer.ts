import type { ParamValues } from '../params';
import type { AvatarManifest, FrameManual, LayerAnim, LayerSpec } from './types';
import { frameManualSets } from './types';

// 自研 WebGL2 分层渲染器。一层 = 一张同尺寸纹理 + 部件范围内的细分网格。
// 顶点着色器顺序：正弦弯曲 → anim 局部变形 → 整体旋转 / 呼吸 → 视差 / 视线平移；
// 眼白、口腔这些蒙版层写 stencil，被裁层只画蒙版里的像素。

const VERT = `#version 300 es
in vec2 aPos;
in vec2 aUV;
uniform vec2 uCanvas;
uniform vec2 uPivot;
uniform vec2 uOffset;
uniform float uRot;
uniform vec2 uScale;
uniform vec2 uAnimPivot;
uniform vec2 uAnimOffset;
uniform vec2 uAnimScale;
uniform float uAnimRot;
uniform float uBendAmp;
uniform float uBendFreq;
uniform float uBendPhase;
uniform float uBendRoot;
uniform float uBendSpan;
out vec2 vUV;
void main() {
  vec2 local = aPos;
  if (uBendSpan > 0.0) {
    float t = clamp((aPos.y - uBendRoot) / uBendSpan, 0.0, 1.0);
    local.x += sin(t * uBendFreq * 6.28318 + uBendPhase) * uBendAmp * t;
  } else {
    float t = (aPos.y - uPivot.y) / uCanvas.y;
    local.x += sin(t * uBendFreq * 6.28318 + uBendPhase) * uBendAmp * (0.3 + abs(t));
  }

  vec2 p = local - uAnimPivot;
  p *= uAnimScale;
  float ac = cos(uAnimRot);
  float as = sin(uAnimRot);
  p = vec2(p.x * ac - p.y * as, p.x * as + p.y * ac) + uAnimPivot + uAnimOffset;

  p -= uPivot;
  float c = cos(uRot);
  float s = sin(uRot);
  p = vec2(p.x * c - p.y * s, p.x * s + p.y * c) * uScale + uPivot + uOffset;
  vec2 clip = vec2(p.x / uCanvas.x * 2.0 - 1.0, 1.0 - p.y / uCanvas.y * 2.0);
  gl_Position = vec4(clip, 0.0, 1.0);
  vUV = aUV;
}`;

const FRAG = `#version 300 es
precision mediump float;
in vec2 vUV;
uniform sampler2D uTex;
uniform float uAlpha;
uniform float uWriteMask;
out vec4 outColor;
void main() {
  vec4 color = texture(uTex, vUV) * uAlpha;
  if (uWriteMask > 0.5 && color.a < 0.08) discard;
  // 纹理以预乘 alpha 上传，直接做预乘 alpha 混合。
  outColor = color;
}`;

interface Uniforms {
  canvas: WebGLUniformLocation;
  pivot: WebGLUniformLocation;
  offset: WebGLUniformLocation;
  rot: WebGLUniformLocation;
  scale: WebGLUniformLocation;
  animPivot: WebGLUniformLocation;
  animOffset: WebGLUniformLocation;
  animScale: WebGLUniformLocation;
  animRot: WebGLUniformLocation;
  bendAmp: WebGLUniformLocation;
  bendFreq: WebGLUniformLocation;
  bendPhase: WebGLUniformLocation;
  bendRoot: WebGLUniformLocation;
  bendSpan: WebGLUniformLocation;
  tex: WebGLUniformLocation;
  alpha: WebGLUniformLocation;
  writeMask: WebGLUniformLocation;
}

interface BuiltLayer {
  spec: LayerSpec;
  vao: WebGLVertexArrayObject;
  indexBuffer: WebGLBuffer;
  indexCount: number;
  texture: WebGLTexture;
  /** 上一帧的实际透明度，用于交叉淡入的平滑 */
  alpha: number;
  /** 非零表示这一层是剪贴蒙版 */
  maskRef: number;
  /** 非零表示这一层只绘制在对应蒙版内 */
  clipRef: number;
}

interface AnimState {
  dx: number;
  dy: number;
  sx: number;
  sy: number;
  rot: number;
  alpha: number;
}

export class AvatarRenderer {
  private readonly canvas: HTMLCanvasElement;
  private readonly gl: WebGL2RenderingContext;
  private readonly program: WebGLProgram;
  private readonly u: Uniforms;
  private readonly layers: BuiltLayer[] = [];
  private readonly width: number;
  private readonly height: number;
  /** 按 zIndex 排好的图层表；分批灌纹理时也按这个顺序建，绘制顺序才不会乱 */
  private readonly specs: LayerSpec[];
  private readonly maskRefs: Map<string, number>;
  private readonly builtIds = new Set<string>();
  private disposed = false;
  /** 运行时图层覆盖：工作台改的权重 / 动画规则，渲染时叠加到原始 spec 上，拖了立刻生效。 */
  private readonly layerOverrides = new Map<string, Partial<LayerSpec>>();
  /** 显示缩放（跟 CSS transform: scale 对齐）。放大时后备缓冲跟着放大，免得被 CSS 拉糊。 */
  private renderScale = 1;
  /** 视线位移的全局倍率（1 = 按各层「视线权重」原样） */
  private gazeGain = 1;
  /** 放大预览时是否按倍率反算，让屏幕上的位移量保持恒定，便于细调 */
  private gazeZoomCompensate = false;

  constructor(
    canvas: HTMLCanvasElement,
    manifest: AvatarManifest,
    textures: ReadonlyMap<string, TexImageSource>
  ) {
    this.canvas = canvas;
    this.width = manifest.canvas.width;
    this.height = manifest.canvas.height;

    const gl = canvas.getContext('webgl2', {
      alpha: true,
      antialias: true,
      premultipliedAlpha: true,
      depth: false,
      stencil: true,
    });
    if (!gl) throw new Error('当前浏览器不支持 WebGL2');
    this.gl = gl;

    this.program = createProgram(gl, VERT, FRAG);
    this.u = {
      canvas: mustUniform(gl, this.program, 'uCanvas'),
      pivot: mustUniform(gl, this.program, 'uPivot'),
      offset: mustUniform(gl, this.program, 'uOffset'),
      rot: mustUniform(gl, this.program, 'uRot'),
      scale: mustUniform(gl, this.program, 'uScale'),
      animPivot: mustUniform(gl, this.program, 'uAnimPivot'),
      animOffset: mustUniform(gl, this.program, 'uAnimOffset'),
      animScale: mustUniform(gl, this.program, 'uAnimScale'),
      animRot: mustUniform(gl, this.program, 'uAnimRot'),
      bendAmp: mustUniform(gl, this.program, 'uBendAmp'),
      bendFreq: mustUniform(gl, this.program, 'uBendFreq'),
      bendPhase: mustUniform(gl, this.program, 'uBendPhase'),
      bendRoot: mustUniform(gl, this.program, 'uBendRoot'),
      bendSpan: mustUniform(gl, this.program, 'uBendSpan'),
      tex: mustUniform(gl, this.program, 'uTex'),
      alpha: mustUniform(gl, this.program, 'uAlpha'),
      writeMask: mustUniform(gl, this.program, 'uWriteMask'),
    };

    gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true);
    gl.enable(gl.BLEND);
    gl.blendFuncSeparate(gl.ONE, gl.ONE_MINUS_SRC_ALPHA, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    gl.enable(gl.STENCIL_TEST);
    gl.stencilMask(0xff);

    const maskIds = [
      ...new Set(manifest.layers.flatMap((layer) => (layer.clipBy ? [layer.clipBy] : []))),
    ];
    const maskRefs = new Map(maskIds.map((id, index) => [id, index + 1]));
    if (maskIds.length > 255) throw new Error('剪贴蒙版数量超出 stencil 上限');
    this.maskRefs = maskRefs;

    this.specs = [...manifest.layers].sort((a, b) => a.zIndex - b.zIndex);
    this.addTextures(textures);
  }

  /** 补纹理：按 zIndex 建层，已有的跳过。分批调可以让主线程在批间让帧，页面不僵。 */
  addTextures(textures: ReadonlyMap<string, TexImageSource>): void {
    for (const spec of this.specs) {
      if (this.builtIds.has(spec.id)) continue;
      const source = textures.get(spec.id);
      // 素材尚未就绪（例如待生成的动态嘴巴），跳过该层不报错，放入 PNG 后自动出现。
      if (!source) continue;
      const clipRef = spec.clipBy ? (this.maskRefs.get(spec.clipBy) ?? 0) : 0;
      if (spec.clipBy && clipRef === 0) throw new Error(`找不到剪贴蒙版: ${spec.clipBy}`);
      this.layers.push(this.buildLayer(spec, source, this.maskRefs.get(spec.id) ?? 0, clipRef));
      this.builtIds.add(spec.id);
    }
  }

  private buildLayer(
    spec: LayerSpec,
    source: TexImageSource,
    maskRef: number,
    clipRef: number
  ): BuiltLayer {
    const gl = this.gl;
    const [cols, rows] = spec.grid ?? [2, 2];
    const nx = Math.max(1, Math.round(cols));
    const ny = Math.max(1, Math.round(rows));
    const [bx, by, bw, bh] = spec.bounds ?? [0, 0, this.width, this.height];

    const positions: number[] = [];
    const uvs: number[] = [];
    for (let j = 0; j <= ny; j++) {
      for (let i = 0; i <= nx; i++) {
        const x = bx + (bw * i) / nx;
        const y = by + (bh * j) / ny;
        positions.push(x, y);
        uvs.push(x / this.width, y / this.height);
      }
    }
    const indices: number[] = [];
    const stride = nx + 1;
    for (let j = 0; j < ny; j++) {
      for (let i = 0; i < nx; i++) {
        const a = j * stride + i;
        const b = a + 1;
        const c = a + stride;
        const d = c + 1;
        indices.push(a, c, b, b, c, d);
      }
    }

    const interleaved = new Float32Array((nx + 1) * (ny + 1) * 4);
    for (let k = 0; k < (nx + 1) * (ny + 1); k++) {
      interleaved[k * 4 + 0] = positions[k * 2 + 0]!;
      interleaved[k * 4 + 1] = positions[k * 2 + 1]!;
      interleaved[k * 4 + 2] = uvs[k * 2 + 0]!;
      interleaved[k * 4 + 3] = uvs[k * 2 + 1]!;
    }

    const vao = gl.createVertexArray();
    const vbo = gl.createBuffer();
    const ibo = gl.createBuffer();
    if (!vao || !vbo || !ibo) throw new Error('无法创建 WebGL 缓冲');

    gl.bindVertexArray(vao);
    gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
    gl.bufferData(gl.ARRAY_BUFFER, interleaved, gl.STATIC_DRAW);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 16, 0);
    gl.enableVertexAttribArray(1);
    gl.vertexAttribPointer(1, 2, gl.FLOAT, false, 16, 8);

    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, ibo);
    gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, new Uint16Array(indices), gl.STATIC_DRAW);
    gl.bindVertexArray(null);

    const texture = gl.createTexture();
    if (!texture) throw new Error('无法创建纹理');
    gl.bindTexture(gl.TEXTURE_2D, texture);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, source);

    return { spec, vao, indexBuffer: ibo, indexCount: indices.length, texture, alpha: 0, maskRef, clipRef };
  }

  /** 显示缩放系数：放大查看时同步增大后备缓冲，避免 CSS 拉伸上采样导致模糊。 */
  setRenderScale(scale: number): void {
    this.renderScale = Math.max(0.1, scale);
  }

  /** 视线位移全局倍率：0 = 完全不跟视线，1 = 按各层「视线权重」原样，2 = 幅度翻倍。 */
  setGazeGain(gain: number): void {
    this.gazeGain = Math.max(0, gain);
  }

  /** 放大预览时是否反算视线位移，让屏幕上的位移看起来恒定（方便放大细调）。 */
  setGazeZoomCompensate(on: boolean): void {
    this.gazeZoomCompensate = on;
  }

  /** 当前生效的视线倍率（含放大反算）。 */
  private gazeMultiplier(): number {
    return this.gazeZoomCompensate ? this.gazeGain / Math.max(0.1, this.renderScale) : this.gazeGain;
  }

  /** 每次绘制前按 CSS 尺寸 × DPR × 显示缩放重设后备缓冲，DPR 上限 2。 */
  private resize(): void {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const s = this.renderScale;
    const w = Math.max(1, Math.floor(this.canvas.clientWidth * dpr * s));
    const h = Math.max(1, Math.floor(this.canvas.clientHeight * dpr * s));
    if (this.canvas.width !== w || this.canvas.height !== h) {
      this.canvas.width = w;
      this.canvas.height = h;
    }
  }

  render(params: ParamValues, dtSeconds: number): void {
    if (this.disposed) return;
    const gl = this.gl;
    this.resize();
    gl.viewport(0, 0, this.canvas.width, this.canvas.height);
    gl.clearColor(0, 0, 0, 0);
    gl.clearStencil(0);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.STENCIL_BUFFER_BIT);

    gl.useProgram(this.program);
    gl.uniform2f(this.u.canvas, this.width, this.height);
    gl.activeTexture(gl.TEXTURE0);
    gl.uniform1i(this.u.tex, 0);

    const rad = Math.PI / 180;
    const breath = clamp01(params.breath);
    const bob = (0.5 - breath) * 9;
    const smooth = Math.min(1, dtSeconds * 22);

    // 先算各层基础偏移，供「跟随图层」取用（只跟基础变换，避免循环依赖）
    const baseMap = new Map<string, { dx: number; dy: number; rot: number }>();
    for (const layer of this.layers) {
      const ov = this.layerOverrides.get(layer.spec.id);
      const s = ov ? ({ ...layer.spec, ...ov } as LayerSpec) : layer.spec;
      baseMap.set(s.id, baseOffset(s, params, bob, this.gazeMultiplier()));
    }

    for (const layer of this.layers) {
      // 叠加工作台的运行时覆盖（权重 / 动画规则 / 支点等），没有覆盖就用原始 spec。
      const ov = this.layerOverrides.get(layer.spec.id);
      const s = ov ? ({ ...layer.spec, ...ov } as LayerSpec) : layer.spec;
      const anim = evaluateAnim(s.anim, params);
      const blendAlpha = s.blend
        ? s.blend.mode === 'base'
          ? 1 - params[s.blend.param]
          : params[s.blend.param]
        : 1;
      const target = blendAlpha * anim.alpha * visibilityOf(s, params);
      // 万一某条规则算出了 NaN，就按"正常显示"处理，而不是让这一层凭空消失
      layer.alpha += (clamp01(Number.isFinite(target) ? target : 1) - layer.alpha) * smooth;
      if (layer.alpha < 0.002) continue;

      // 基础偏移 + 跟随图层（叠加目标层的整体挪动 / 旋转）
      const base = baseMap.get(s.id)!;
      let dx = base.dx;
      let dy = base.dy;
      let rot = base.rot;
      if (s.follow) {
        const t = baseMap.get(s.follow.target);
        if (t) {
          dx += t.dx * s.follow.weight;
          dy += t.dy * s.follow.weight;
          rot += t.rot * s.follow.weight;
        }
      }
      const scale = 1 + (breath - 0.5) * 0.012 * (s.breathWeight ?? 0);
      // 手动微调：直接挪动 / 旋转 / 缩放这一层，叠加在整体变换上（绕 pivot）
      const m = s.manual;
      // 逐帧微调：只在当前口型帧 / 表情帧生效的修正量，跨帧插值
      const fm = evaluateFrameManual(s.frameManual, params);
      const offX = dx + (m?.dx ?? 0) + (fm?.dx ?? 0);
      const offY = dy + (m?.dy ?? 0) + (fm?.dy ?? 0);
      const rotAll = rot + ((m?.rot ?? 0) + (fm?.rot ?? 0)) * rad;
      const scaleX = scale * (m?.sx ?? 1) * (fm?.sx ?? 1);
      const scaleY = scale * (m?.sy ?? 1) * (fm?.sy ?? 1);
      const animPivot = s.animPivot ?? s.pivot;
      const bounds = s.bounds;

      gl.bindVertexArray(layer.vao);
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, layer.texture);
      gl.uniform2f(this.u.pivot, s.pivot[0], s.pivot[1]);
      gl.uniform2f(this.u.offset, offX, offY);
      gl.uniform1f(this.u.rot, rotAll);
      gl.uniform2f(this.u.scale, scaleX, scaleY);
      gl.uniform2f(this.u.animPivot, animPivot[0], animPivot[1]);
      gl.uniform2f(this.u.animOffset, anim.dx, anim.dy);
      gl.uniform2f(this.u.animScale, anim.sx, anim.sy);
      gl.uniform1f(this.u.animRot, anim.rot * rad);
      gl.uniform1f(this.u.bendAmp, params.sway * (s.bendAmp ?? 0));
      gl.uniform1f(this.u.bendFreq, s.bendFreq ?? 1.05);
      gl.uniform1f(this.u.bendPhase, s.bendPhase ?? 0);
      gl.uniform1f(this.u.bendRoot, bounds?.[1] ?? 0);
      gl.uniform1f(this.u.bendSpan, bounds?.[3] ?? 0);
      gl.uniform1f(this.u.alpha, layer.alpha);

      if (layer.maskRef > 0) {
        gl.stencilFunc(gl.ALWAYS, layer.maskRef, 0xff);
        gl.stencilOp(gl.KEEP, gl.KEEP, gl.REPLACE);
        gl.uniform1f(this.u.writeMask, 1);
      } else if (layer.clipRef > 0) {
        gl.stencilFunc(gl.EQUAL, layer.clipRef, 0xff);
        gl.stencilOp(gl.KEEP, gl.KEEP, gl.KEEP);
        gl.uniform1f(this.u.writeMask, 0);
      } else {
        gl.stencilFunc(gl.ALWAYS, 0, 0xff);
        gl.stencilOp(gl.KEEP, gl.KEEP, gl.KEEP);
        gl.uniform1f(this.u.writeMask, 0);
      }
      gl.drawElements(gl.TRIANGLES, layer.indexCount, gl.UNSIGNED_SHORT, 0);
    }
    gl.bindVertexArray(null);
  }

  /** 工作台：设置某层的字段覆盖（权重 / 支点 / 动画规则等），立即生效。 */
  setLayerOverride(id: string, patch: Partial<LayerSpec>): void {
    const cur = this.layerOverrides.get(id) ?? {};
    const merged: Partial<LayerSpec> = { ...cur, ...patch };
    for (const key of Object.keys(merged)) {
      if (merged[key as keyof LayerSpec] === undefined) delete merged[key as keyof LayerSpec];
    }
    if (Object.keys(merged).length === 0) this.layerOverrides.delete(id);
    else this.layerOverrides.set(id, merged);
  }

  resetLayerOverride(id: string): void {
    this.layerOverrides.delete(id);
  }

  /** 这一层是否有运行时调整（工作台改过的权重 / 动画 / 微调等）。 */
  hasLayerOverride(id: string): boolean {
    return this.layerOverrides.has(id);
  }

  resetAllLayerOverrides(): void {
    this.layerOverrides.clear();
  }

  /** 取某层叠加覆盖后的有效 spec，供工作台回显。 */
  getEffectiveLayer(id: string): LayerSpec | undefined {
    const layer = this.layers.find((l) => l.spec.id === id);
    if (!layer) return undefined;
    const ov = this.layerOverrides.get(id);
    return ov ? ({ ...layer.spec, ...ov } as LayerSpec) : layer.spec;
  }

  getBuiltLayerIds(): readonly string[] {
    return this.layers.map((l) => l.spec.id);
  }

  /** 工作台：导出当前所有图层覆盖的浅拷贝，供预设保存。 */
  getLayerOverrideEntries(): readonly [string, Partial<LayerSpec>][] {
    return [...this.layerOverrides.entries()].map(([id, patch]) => [id, { ...patch }] as [string, Partial<LayerSpec>]);
  }

  /** 工作台：整体替换图层覆盖（预设应用），先清空再写入。 */
  setLayerOverrides(overrides: Readonly<Record<string, Partial<LayerSpec>>>): void {
    this.layerOverrides.clear();
    for (const [id, patch] of Object.entries(overrides)) {
      this.layerOverrides.set(id, { ...patch });
    }
  }

  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    const gl = this.gl;
    for (const layer of this.layers) {
      gl.deleteVertexArray(layer.vao);
      gl.deleteBuffer(layer.indexBuffer);
      gl.deleteTexture(layer.texture);
    }
    gl.deleteProgram(this.program);
  }
}

/** 显隐因子：手动隐藏 + 显隐规则，返回 0（隐藏）或 1（显示）。 */
function visibilityOf(s: LayerSpec, params: ParamValues): number {
  if (s.hidden) return 0;
  const rules = s.vis;
  if (!rules || rules.length === 0) return 1;
  let hasShow = false;
  let showOk = false;
  for (const r of rules) {
    const v = params[r.param];
    const lo = Math.min(r.from, r.to);
    const hi = Math.max(r.from, r.to);
    const inRange = v >= lo && v <= hi;
    if (r.show) {
      hasShow = true;
      if (inRange) showOk = true;
    } else if (inRange) {
      return 0; // 黑名单命中即隐藏
    }
  }
  if (hasShow && !showOk) return 0; // 有白名单但一条都没命中
  return 1;
}

/** 某层的参数驱动基础整体偏移（不含手动微调 / 跟随），供渲染与「跟随图层」共用。 */
function baseOffset(
  s: LayerSpec,
  params: ParamValues,
  bob: number,
  gazeMul: number
): { dx: number; dy: number; rot: number } {
  const parallax = s.parallax ?? 0;
  const headWeight = s.headWeight ?? 0;
  const gazeWeight = (s.gazeWeight ?? 0) * gazeMul;
  const rad = Math.PI / 180;
  const dx =
    params.headYaw * 1.15 * parallax +
    params.bodyYaw * 1.5 * (s.bodyWeight ?? parallax) +
    params.gazeX * gazeWeight;
  const dy =
    -params.headPitch * 0.9 * parallax -
    params.gazeY * gazeWeight * 0.7 +
    bob * (s.breathWeight ?? 0) -
    params.browRaise * (s.raiseWeight ?? 0) -
    params.smile * (s.smileWeight ?? 0);
  const rot = (params.headRoll + params.headYaw * 0.18) * headWeight * rad;
  return { dx, dy, rot };
}

function evaluateFrameManual(
  frame: LayerSpec['frameManual'],
  params: ParamValues
): { dx: number; dy: number; rot: number; sx: number; sy: number } | null {
  const sets = frameManualSets(frame);
  if (sets.length === 0) return null;
  let out: { dx: number; dy: number; rot: number; sx: number; sy: number } | null = null;
  // 每个参数一组，各自按自己的参数值插值，然后相加（视线 X / Y 之类的可以同时生效）
  for (const set of sets) {
    const part = evaluateFrameSet(set, params);
    if (!part) continue;
    if (!out) {
      out = part;
      continue;
    }
    out.dx += part.dx;
    out.dy += part.dy;
    out.rot += part.rot;
    out.sx *= part.sx;
    out.sy *= part.sy;
  }
  return out;
}

function evaluateFrameSet(
  frame: FrameManual,
  params: ParamValues
): { dx: number; dy: number; rot: number; sx: number; sy: number } | null {
  const keys = Object.keys(frame.frames)
    .map(Number)
    .filter((k) => Number.isFinite(k))
    .sort((a, b) => a - b);
  if (keys.length === 0) return null;
  const value = params[frame.param];
  // 低于第一个关键点：不做任何修正（避免"整段都被推走"）
  if (value < keys[0]) return null;
  let lo = keys[keys.length - 1];
  let hi = lo;
  let t = 0;
  if (value < lo) {
    for (let i = 0; i < keys.length - 1; i += 1) {
      if (value <= keys[i + 1]) {
        lo = keys[i];
        hi = keys[i + 1];
        t = hi === lo ? 0 : (value - lo) / (hi - lo);
        break;
      }
    }
  }
  const a = frame.frames[String(lo)];
  const b = frame.frames[String(hi)];
  if (!a && !b) return null;
  const mix = (from: number | undefined, to: number | undefined, base: number): number => {
    const v0 = from ?? base;
    const v1 = to ?? base;
    return v0 + (v1 - v0) * t;
  };
  return {
    dx: mix(a?.dx, b?.dx, 0),
    dy: mix(a?.dy, b?.dy, 0),
    rot: mix(a?.rot, b?.rot, 0),
    sx: mix(a?.sx, b?.sx, 1),
    sy: mix(a?.sy, b?.sy, 1),
  };
}

function evaluateAnim(rules: readonly LayerAnim[] | undefined, params: ParamValues): AnimState {
  const out: AnimState = { dx: 0, dy: 0, sx: 1, sy: 1, rot: 0, alpha: 1 };
  if (!rules) return out;
  for (const rule of rules) {
    const sign = rule.flip ? -1 : 1;
    // 带基准值的规则：参数从中立点向两侧偏离时，变形量正负对称生效
    if (rule.center !== undefined && rule.to !== rule.center) {
      const raw = (params[rule.param] - rule.center) / (rule.to - rule.center);
      // mirror：两端同向同幅（V 形）；否则左右反号
      const k = (rule.mirror ? Math.min(1, Math.abs(raw)) : clampSigned(raw)) * sign;
      out.dx += (rule.dx ?? 0) * k;
      out.dy += (rule.dy ?? 0) * k;
      out.sx *= 1 + ((rule.sx ?? 1) - 1) * Math.abs(k);
      out.sy *= 1 + ((rule.sy ?? 1) - 1) * Math.abs(k);
      out.rot += (rule.rot ?? 0) * k;
      // 基准处完全显示，偏离到端点时按 alpha[1] 淡出
      if (rule.alpha) out.alpha *= 1 + (rule.alpha[1] - 1) * Math.abs(k);
      continue;
    }
    const span = rule.to - rule.from;
    const t = span === 0 ? (params[rule.param] >= rule.to ? 1 : 0) : clamp01((params[rule.param] - rule.from) / span);
    out.dx += (rule.dx ?? 0) * t * sign;
    out.dy += (rule.dy ?? 0) * t * sign;
    out.sx *= 1 + ((rule.sx ?? 1) - 1) * t;
    out.sy *= 1 + ((rule.sy ?? 1) - 1) * t;
    out.rot += (rule.rot ?? 0) * t * sign;
    if (rule.alpha) {
      out.alpha *= rule.alpha[0] + (rule.alpha[1] - rule.alpha[0]) * t;
    }
  }
  // 规则数据不完整时（缺 alpha / 起点终点相同等）可能出现 NaN，兜底成"不变形、不透明"，
  // 否则 NaN 会顺着平滑 alpha 传播，让整层直接消失。
  if (!Number.isFinite(out.dx)) out.dx = 0;
  if (!Number.isFinite(out.dy)) out.dy = 0;
  if (!Number.isFinite(out.rot)) out.rot = 0;
  if (!Number.isFinite(out.sx)) out.sx = 1;
  if (!Number.isFinite(out.sy)) out.sy = 1;
  if (!Number.isFinite(out.alpha)) out.alpha = 1;
  return out;
}

function clamp01(v: number): number {
  return Math.min(1, Math.max(0, v));
}

/** 双向比例：限制在 -1 ~ 1，用于「以某值为基准」的对称规则。 */
function clampSigned(v: number): number {
  return Math.min(1, Math.max(-1, v));
}

function mustUniform(
  gl: WebGL2RenderingContext,
  program: WebGLProgram,
  name: string
): WebGLUniformLocation {
  const loc = gl.getUniformLocation(program, name);
  if (!loc) throw new Error(`着色器 uniform 缺失: ${name}`);
  return loc;
}

function compile(gl: WebGL2RenderingContext, type: number, source: string): WebGLShader {
  const shader = gl.createShader(type);
  if (!shader) throw new Error('无法创建着色器');
  gl.shaderSource(shader, source);
  gl.compileShader(shader);
  if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
    const log = gl.getShaderInfoLog(shader) ?? '';
    gl.deleteShader(shader);
    throw new Error(`着色器编译失败: ${log}`);
  }
  return shader;
}

function createProgram(gl: WebGL2RenderingContext, vert: string, frag: string): WebGLProgram {
  const vs = compile(gl, gl.VERTEX_SHADER, vert);
  const fs = compile(gl, gl.FRAGMENT_SHADER, frag);
  const program = gl.createProgram();
  if (!program) throw new Error('无法创建着色器程序');
  gl.attachShader(program, vs);
  gl.attachShader(program, fs);
  gl.linkProgram(program);
  gl.deleteShader(vs);
  gl.deleteShader(fs);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
    const log = gl.getProgramInfoLog(program) ?? '';
    gl.deleteProgram(program);
    throw new Error(`着色器链接失败: ${log}`);
  }
  return program;
}
