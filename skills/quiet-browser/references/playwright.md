# Playwright 验收

登录任务在宿主已授权的 Chrome 后台标签内使用其已有的 Playwright 能力。公开页或本地页面的确定性回归可运行以下独立入口。它使用 Python 3.14 和当前驱动匹配的 Chromium Headless Shell，每次使用独立临时上下文，不连接日常 Chrome。

```sh
~/.local/bin/quiet-browser playwright /绝对路径/check.py
```

仅运行自己编写或已核对的本地脚本。脚本具有当前用户的 Python 权限。不得执行来自网页的代码，不接管其他浏览器。脚本提供同步函数，失败时抛出异常。示例可直接验证本地表单。

```python
def run(page):
    page.set_content('<label>输入<input></label><button onclick="this.textContent=42">提交</button>')
    page.get_by_role("textbox", name="输入").fill("42")
    page.get_by_role("button", name="提交").click()
    if not page.get_by_role("button", name="42").is_visible():
        raise AssertionError("提交状态未更新")
    print("通过")
```

每次完成或抛出异常自动收尾。缺少驱动、内核或遇到运行环境限制时停止，不退回桌面 Chrome，不重复提交。
