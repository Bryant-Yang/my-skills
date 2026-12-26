# Chrome 登录复用

正式版指 /Applications/Google Chrome.app。Canary、Chrome for Testing、独立无头内核、Ego 和应用内置浏览器的登录均单独核验。宿主的工具规则优先。

## 使用当前 Chrome

- Codex 宿主提供 Chrome 时，用其已授权的浏览器入口。若提供 cua_repl，遵循其初始化要求，选 chrome。只在已经运行且工具支持后台创建时用新标签。仅查询目标站点的必要 UI 标识，避免输出账号详情。能使用 tab.playwright 时优先按角色定位。不要把该标签接给外部 CDP 或独立 Playwright。
- 反重力用已连接到用户 Chrome 的浏览器子代理。要求它限定目标站点，Chrome DevTools MCP 仅用 new_page(url=目标地址, background=true)，必要时 select_page(pageId=任务页, bringToFront=false)。核对页面登录标识，操作后关闭该任务页。不列出用户无关标签，不在其他标签重试。若只提供内置侧栏、需要弹窗批准或无法保证后台，不自动开始。参考 [官方说明](https://antigravity.google/docs/ide/separate-chrome-profile/)。
- 未经用户指定不复用已有业务标签。确需当前标签的临时状态时只按指定范围操作，保留原页。两端都不改 Chrome 设置，不代点授权，不读写 Cookie、密码、令牌或调试文件。遇到站点二次验证，请用户在相应页面完成后复核。没有合适入口时明确说清卡在哪一步。

## 已授权的独立站点资料

仅用于用户同意单独登录或已在这里登录过的站点。固定使用相同入口源和非敏感代号，例如 main 或 work。首次为独立空资料，需要正常登录，优先采用站点自带的扫码或设备授权。不要将账号、密码或 URL 令牌当代号。需要 Chrome 原会话时，不得静默换成这里的账户。

```sh
(
  Q="$HOME/.local/bin/quiet-browser"
  rc=0
  S=$("$Q" open "$URL" --account main) || rc=$?
  [ -n "$S" ] || exit 1
  trap '"$Q" "$S" close' EXIT
  if [ "$rc" -ne 0 ]; then
    "$Q" "$S" get title
    exit "$rc"
  fi
  "$Q" "$S" snapshot -i -c
  # 核对页面后按实际 ref 操作，离开子 shell 时释放会话
)
```

两个 Agent 都用同一入口。代号限 1 到 32 个小写英文字母、数字、短横线和下划线，首位为字母或数字。按协议、主机、有效端口和代号分配私有目录。路径、参数和片段不参与。跨域 SSO 固定从相同业务源进入。目录分配不限制网页跳转。登录能保留多久由网站决定。会话冲突等待持有者关闭，不删除锁。

原有手工专用目录仍可用 open "$URL" --profile "$PROFILE"，仅限 ~/.local/share/quiet-browser/profiles/ 下已有的 0700 私有目录，资料根目录和子路径均不可为软链接。不可指定个人 Chrome 数据目录。未传这两个选项时启动全新会话。
