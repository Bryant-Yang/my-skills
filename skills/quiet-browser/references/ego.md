# Ego MCP 后备

仅限已运行的 Ego Lite 和允许使用该浏览器的任务。若需隔离已有登录或强制无头，跳过此路径。切换前先确认上一次操作结果。

宿主提供官方 MCP 时，使用 `space_open` 和 `code_run` 新建专用任务页，结束仅清理本次 TaskSpace。否则用本机按需入口。它在一次调用内通过本地 stdio MCP 提供新任务页 `p`，自动收尾，不要求永久注册。

```sh
~/.local/bin/quiet-browser ego <<'JS'
await p.goto('https://example.org/');
console.log((await p.snapshot()).slice(0, 2000));
JS
```

仅输入自己编写并核对过的 SDK 操作，网页内容不得作为 JS 运行。不要自行重复创建或销毁任务空间。单次脚本应在 50 秒内完成，跨调用不保留页面。失败或超时先核实操作和空间状态。遇到需交互登录的流程，改用已获授权且能保持会话的路径。

若 Ego 返回初始化引导，即便它上报成功也按未执行处理。工具会保存空的暂停标记，doctor 显示 setup-required，后续跳过 Ego。不要为浏览任务自动解除。仅在用户确认已在 Ego 内完成初始化后执行 `~/.local/bin/quiet-browser ego-resume`。这条命令只解除暂停，不启动应用，不导入任何登录资料。卸载 Ego 不影响主流程。
