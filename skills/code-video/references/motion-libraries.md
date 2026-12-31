# 动效工具与透明层导出

先用现有工程能复现时间轴的工具。下列入口是备选项，安装或引入依赖前核对项目版本与授权。发布或集成编辑器时查所用版本的许可原文，包括插件和素材。可从 [GSAP 条款](https://gsap.com/community/standard-license/) 和 [Remotion 许可说明](https://www.remotion.dev/docs/license) 核对用途。使用 LYGIA、Typed.js 或 spine-runtimes 时也要分别核对。效果相近的候选有 GL Transitions、typewriter-effect、Rive 与 Inochi2D。

| 仓库 | 安装或入口 | 适合的任务及复核点 |
| --- | --- | --- |
| **`WoYun520/codefilm-studio`** | `npx skills add WoYun520/codefilm-studio` | Canvas 与 WebGL2 产品短片，先用关键帧接触表检查风格与节奏 |
| **`heygen-com/hyperframes`** | [桥接说明](hyperframes-bridge.md) | 合成 HTML、CSS、GSAP 与 Three.js 时间轴，先检查现有工程的导出能力 |
| **`greensock/GSAP`** | `npm i gsap` | 文字、形状和布局变化，用暂停的时间轴按秒 seek |
| **`juliangarnier/anime`** | `npm i animejs` | 微交互与矢量曲线，核对 seek 时间单位并固定随机输入 |
| **`paper-design/shaders`** | `npm i @paper-design/shaders` | 光效、渐变和噪声，把时间参数显式传给着色器 |
| **`mrdoob/three.js`** | `npm i three` | 三维场景，按下游合成要求核对颜色空间与色调映射 |
| **`theatre-js/theatre`** | `npm i @theatre/core @theatre/studio` | 可编辑的贝塞尔关键帧，保存动画状态并验证指定时刻回放 |
| **`academa-labs/manimgx`** | `pip install manimgx` | 数学或算法推演，先验证目标平台的渲染后端 |

## 互补代码视频技能（按实际可用性选择）

- **`nano-code2video`**（全局 `~/.agents/skills/nano-code2video`，上游 `NVlabs/nanolize`）：适合无真实口播的纯程序动画与 Python2D / Three.js / ModernGL / Blender `bpy` / C++17 光追短片。其 **1–4 扁平文件 + 单 `SHOTS` 表防膨胀纪律**、**单张 `4×2` 接触表低轮次 look-dev**、**`N_FRAMES`/`N_SAMPLES` 精确时长锁死**，以及 `assets/capture.cjs`（Blob 双缓冲 + `--expose-gc` + 直喂 FFmpeg，macOS 需改 `.app` Chrome 路径与 Metal ANGLE，FFmpeg 9 抽帧用 `-fps_mode vfr`）可按需借鉴。
- **`cinetic-studio`**（全局 `~/.agents/skills/cinetic-studio`，MIT，已补 `skia-python 144` 空格修复）：Python + Skia + HarfBuzz + OpenCV 原生 1080p60 商业发布片工作室，内置 `fx.py` 无 GPU 特效、`Cue.follow` 随动声像、双遍 `-14 LUFS` 混音与 `review.py` Rec.709 严帧率音画回检。
- **`astra-animation`**（全局 `~/.agents/skills/astra-animation`，纯 MIT 代码包）：Three.js / Blender 一镜到底连续单镜头 3D 产品与角色短片，内置 `motion.mjs` 单调样条、`motion_check.py` 渲染前零像素滑手/折角物理门禁、`mix_film.py` 与 `check_film.py`。
- **`animation-engine`** 可用于 9:16 竖屏 ModernGL 角色短片。

## 透明层与逐帧导出

[DOM 导出器](../scripts/render-dom-prores.mjs) 适合本地可信页面。示例使用项目已有的 Puppeteer 或 Playwright、Chromium、FFmpeg 与 ffprobe。

```bash
node <skill-dir>/scripts/render-dom-prores.mjs --html overlay.html --out overlay.mov \
  --chrome <browser> --dependency-root <project> --duration 3 --fps 24 --codec prores4444 --alpha
```

- 虚拟时钟控制页面里的 `requestAnimationFrame`、`setTimeout`、`performance.now()` 和 `Date.now()`，固定随机种子。每帧可用 `window.renderAt(t)` 按秒定位。就绪信号在首帧前等待，不能依赖尚未步进的定时器。
- CSS、Web Animations、媒体播放和 `setInterval` 不随这套时钟自动步进。将动画暂停并从 `renderAt` 显式设置 [currentTime](https://developer.mozilla.org/en-US/docs/Web/API/Animation/currentTime)（毫秒），或改成按时间直接求值。用两次导出的同帧验证可复现性。
- ProRes 4444 走 MOV，使用 `yuva444p10le` 和 [FFmpeg 编码器](https://ffmpeg.org/ffmpeg-codecs.html#ProRes) 的 `-alpha_bits 16`。这项设置不代表原始截图有 16 位透明度精度。解码后检查透明、半透明和不透明区域，再叠到目标底图核对边缘。H.264 和 H.265 用于不带透明通道的成片。
- 指定音轨时先对齐片长。导出器核对帧数、尺寸、透明像素格式与音轨时长后写入目标，仍需按[成片验收](acceptance.md)检查实际内容。
