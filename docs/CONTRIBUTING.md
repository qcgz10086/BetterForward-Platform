# 参与 BetterForward Platform

欢迎用中文或英文反馈问题、提出建议或提交代码。这个仓库维护 BetterForward Platform 的 Web 控制台、Telegram Mini App 和机器人托管服务。

## 反馈问题

- **使用问题和故障**　先[搜索已有讨论](https://github.com/qcgz10086/BetterForward-Platform/issues)，找不到相同问题时[提交故障报告](https://github.com/qcgz10086/BetterForward-Platform/issues/new?template=bug_report.md)。请写明版本、使用入口、复现步骤和预期结果。
- **功能建议**　[提交功能建议](https://github.com/qcgz10086/BetterForward-Platform/issues/new?template=feature_request.md)，说明实际场景、遇到的限制和希望完成的操作。
- **安全漏洞**　请按[安全政策](SECURITY.md)私下报告。请勿在公开 Issue、PR 或截图中披露漏洞细节。

提交前请移除机器人 Token、私信、用户标识、Webhook 地址和密钥。无需上传完整日志或数据库。

## 提交代码

1. 从 `main` 的最新提交创建工作分支。一次 PR 尽量只解决一个问题。
2. 修改 Python 代码时，在虚拟环境中运行 `python -m pip install -r requirements-dev.txt` 和 `python -m pytest`。修复缺陷时请补充能复现问题的测试。
3. 修改前端时，进入 `web/`，依次运行 `npm ci` 和 `npm run build`。若涉及共享组件，请分别检查 Web 与 Telegram Mini App 的显示和交互。
4. 向本仓库的 `main` 提交 PR，说明改动、验证结果和关联的 Issue。界面改动可附脱敏截图。
