# my-skills

Bryant Yang 的可复用 AI coding agent Skill 合集。

## 安装

```bash
git clone <repo-url> ~/.claude/skills
```

仓库中的每个 Skill 位于 `skills/<name>/`。按所用 agent 的 Skill 目录约定，
复制或链接需要的子目录；不要把整个仓库根目录直接当成单个 Skill。

## Skills

### `code-video`

用代码制作与修复动画、音乐视频和讲解视频，统一视觉叙事、一幕多句音频时间轴、
Canvas/p5 逐帧渲染、可选 HyperFrames 桥接和编码成片验收。提供独立于个人工程路径的
最小 Canvas 样板、[分镜规划与画面复审](skills/code-video/references/scene-review.md)、
免音频关键帧抽检与多页面并行渲染器，以及流/章节/转写技术验证器。

入口：[`skills/code-video/SKILL.md`](skills/code-video/SKILL.md)

验收记录：[`skills/code-video/evals/acceptance.md`](skills/code-video/evals/acceptance.md)

用法：`使用 $code-video，基于这份脚本和已有音频制作一个竖屏讲解视频。`

依赖：使用附带 Canvas 导出工具时需 Node.js、已安装的 puppeteer-core、Chrome/Chromium、
FFmpeg/ffprobe；技术验证器使用 Python 3 标准库。只读视觉审阅无这些运行时依赖。

---

### `cognitive-loading`

从一个具体问题开始，按理解障碍选择示范、预测、纠错和重推。可以用当前项目的代码练习独立判断，也能和用户一起检查图解。普通工作不插课，默认不保存学习档案。

[技能入口](skills/cognitive-loading/SKILL.md) · [对称量化交互示例](skills/cognitive-loading/evals/prediction.html) · [验收场景](skills/cognitive-loading/evals/cases.md)

用法：`用 $cognitive-loading 带我弄懂这个函数。先让我自己推一步，暂时别给答案。`

无必装的外部 Skill。示例可用浏览器本地打开，保留同目录结构中的 `assets/prediction.js`。

---

### `generate-wedding-slideshow`

给一组照片和一段歌单描述，生成一套完整的婚礼展示项目。

**输出：**
- `wedding-starry.html` — 大屏正片（全屏轮播 + 背景音乐）
- `share/` — 带密码保护的网页分享版（Node.js 服务）
- `data/project.json` + `data/playlist.json` — 项目配置

**用法：**

直接告诉 Claude：
```
Use $generate-wedding-slideshow，照片在 /path/to/photos，输出到 /path/to/output，歌单偏甜暖中文流行
```

或手动运行脚本：
```bash
python3 skills/generate-wedding-slideshow/scripts/scaffold_project.py \
  --title "婚礼纪念" \
  --photo-dir /path/to/photos \
  --output-dir /path/to/output \
  --playlist-brief "偏甜暖，中文流行为主"
```

依赖：Python 3、Node.js

---

### `image`

用自然语言生成图片，内置 1050 条 prompt 参考库辅助构建高质量 prompt。

**用法：**

```
/image 画一只在雨中撑伞的猫，赛博朋克风格
```

**配置：**

复制并填写 API key：
```bash
cp skills/image/config.env.example skills/image/config.env
# 编辑 config.env，填入 GPTSAPI_KEY
```

支持模型：`gpt-image-1.5`（默认）、`gemini-2.5-flash-image-hd`

依赖：Python 3、curl

---

### `kimi-acp-communication`

通过 Kimi Code 的 ACP 协议安全地列出、恢复和调用 Kimi session。支持流式回复、
权限默认拒绝、显式修改授权和 ACP 子进程回收，并明确区分“agent 收到消息”和
“已经打开的原生 Kimi TUI 实时刷新”。

入口：`skills/kimi-acp-communication/SKILL.md`

依赖：Python 3.11+、支持 `kimi acp` 的 Kimi Code CLI

---

### `llm-wiki`

为代码库建立和持续维护面向 agent 的结构化 Wiki，包含初始化、索引、演进日志、
校验和查询工作流。

入口：`skills/llm-wiki/SKILL.md`

依赖：Python 3.11+

---

### `wan-weigang-modern-thinking-tools-100`

面向复杂分析与决策的思维工具路由器。先建立问题模型，再从一百个工具中选择一个
主工具和至多三个补充或反证工具，交付结论、机制、行动与更新条件。工具正文按十个
板块延迟加载，并包含触发、输出、目录完整性和跨平台回归证据。

入口：`skills/wan-weigang-modern-thinking-tools-100/SKILL.md`

依赖：Python 3.11+（仅维护校验脚本；普通使用无运行时依赖）

---

### `interactive-courseware-generator`

把单个知识点生成或修复为一页自包含、可操作、可观察、可验证的交互式 HTML
课件。先建立“知识点—变量—控件—现象—对比—结论”映射，再生成页面、可选
教学动作和诚实标注检查边界的验证报告。

入口：`skills/interactive-courseware-generator/SKILL.md`

依赖：Node.js 18+（仅用于确定性 HTML 校验器；生成页本身无第三方运行时依赖）

### `direct-resumable-download`

面向 macOS 的直连分段下载与断点续传工具。通过进程内清除代理环境变量、绑定
物理网卡和 DoH 解析真实 IP 下载文件，不修改 Clash、TUN 或系统网络设置。

入口：`skills/direct-resumable-download/SKILL.md`

依赖：Bash、Python 3、curl（支持网卡绑定）；默认物理网卡为 `en0`。

安装到共享 Skill 目录：

```bash
mkdir -p "$HOME/.agents/skills"
ln -s "$(pwd)/skills/direct-resumable-download" "$HOME/.agents/skills/direct-resumable-download"
```

在本仓库根目录运行，且目标安装路径尚不存在时使用上述命令。
已有安装应先备份，再建立链接。

用法：`使用 $direct-resumable-download，把这个链接下载到指定目录。`

---

### `vcut`

本地离线视频字幕流水线：MLX Qwen3-ASR 转写 + ForcedAligner 字级对齐，Agent 负责校对、翻译，FFmpeg 裁切/烧录成片。全程离线，无需任何 API Key 或在线服务。仅支持 Apple Silicon。

**用法：**

```
Use $vcut，为 /path/to/video.mp4 做中文字幕并烧录成片
```

首次使用先运行 `skills/vcut/scripts/setup.sh`（创建 venv、装依赖、从 HuggingFace
下载模型）。CLI 接口与约束见 `skills/vcut/localcut/README.md`；工作流与验收
要求见 `skills/vcut/SKILL.md`。

---

### `quiet-browser`

在 macOS 上后台操作网页，供 Codex 和 Antigravity 共用。公开页默认使用 agent-browser
和独立无头内核。需要登录时，优先用宿主已获授权的 Chrome 后台标签。
支持按站点和账号隔离的持久会话、Playwright 回归测试和可选的 Ego MCP。

[安装与验证](skills/quiet-browser/README.md) · [技能入口](skills/quiet-browser/SKILL.md) · [登录与授权](skills/quiet-browser/references/login.md)

示例：`用 $quiet-browser 在后台检查本地页面的搜索和筛选功能，验证结果后关闭测试页。`

---

## 从本机 Skill 源同步

仓库只同步白名单中的真实 Skill，不同步嵌套 Git 元数据、缓存或评测工作区：

```bash
scripts/sync-local-skills.sh /path/to/local/myskills
scripts/audit-public.sh
```

当前白名单：

- `kimi-acp-communication`
- `llm-wiki`

`llm-wiki-workspace`、`.git`、`__pycache__`、`.ruff_cache`、日志和字节码不会进入
仓库。`audit-public.sh` 会在发布前检查常见凭据、私钥、机器私有路径、具体
session ID、符号链接和运行产物。
