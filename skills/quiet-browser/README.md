# quiet-browser

macOS 上的后台网页操作 Skill，供 Codex 和 Antigravity 共用。默认用 agent-browser 打开独立无头页面。需要日常 Chrome 的登录时，由 Agent 通过宿主已获授权的 Chrome 后台标签操作。CLI 不导出密码或 Cookie。

| 需求 | 入口 | 登录范围 |
| --- | --- | --- |
| 临时浏览、填表、截图 | `quiet-browser open URL` | 全新会话 |
| 复用正式版 Chrome | [宿主登录指引](references/login.md) | 仅限已经连接且获授权的浏览器 |
| 两个 Agent 轮流使用同一份站点资料 | `quiet-browser open URL --account main` | 首次独立登录，按站点和代号保存 |
| 固定步骤回归 | [Playwright 脚本](references/playwright.md) | 临时无头环境 |
| 已安装并初始化的备用浏览器 | [Ego MCP](references/ego.md) | 可选，缺失时跳过 |

Chrome 本身正在运行不代表 Agent 已获得授权。反重力内置侧栏和日常 Chrome 的登录资料彼此独立。具体站点须在页面上核实登录状态。

## 本地接入

在本目录执行以下命令。需要 macOS 的 `/usr/bin/python3`、可用的 `agent-browser` 和 Playwright 缓存中的 Chromium Headless Shell。独立回归入口使用 `/opt/homebrew/bin/python3.14` 的 Playwright 和对应版本的无头内核。无需 Canary。

```sh
root="$(pwd -P)"
link_if_absent() {
  if [ ! -e "$2" ] && [ ! -L "$2" ]; then
    ln -s "$1" "$2"
  fi
}
mkdir -p "$HOME/.local/bin" "$HOME/.agents/skills"
link_if_absent "$root/scripts/quiet_browser.py" "$HOME/.local/bin/quiet-browser"
link_if_absent "$root" "$HOME/.agents/skills/quiet-browser"
"$HOME/.local/bin/quiet-browser" doctor
```

已有同名入口会保留。若反重力尚未扫描共享技能目录，可在同一终端执行下列命令。新会话中确认能找到 `quiet-browser`。

```sh
mkdir -p "$HOME/.gemini/config/skills"
link_if_absent "$root" "$HOME/.gemini/config/skills/quiet-browser"
```

日常操作按 [SKILL.md](SKILL.md) 执行。只把可信的本地代码交给 Playwright 或 Ego。资料保存在用户目录，避免把资料、浏览器快照、账号信息或调试输出提交到版本库。

## 验证

```sh
/usr/bin/python3 -B -m unittest discover -s tests
```

测试覆盖隔离、回收、启动限制和失败判断，不依赖真实网站或个人账户。真实 Chrome 授权和窗口焦点需要在具体宿主上另行验证。
