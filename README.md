# BetterForward Platform

一个面向多用户的 Telegram 私信转发平台。访客给机器人发私信，管理员在群组中对应的话题内回复。可以通过 Web 控制台或 Telegram Mini App 管理多个机器人。

**原项目：[SideCloudGroup/BetterForward](https://github.com/SideCloudGroup/BetterForward)** · [基准提交 a988627](https://github.com/SideCloudGroup/BetterForward/commit/a9886271af2c0e9fcae74d78a785807291faa866) · [MIT 许可证](LICENSE)

本项目基于 BetterForward 二次开发，保留原项目的消息转发引擎、群内管理命令和单机运行方式。原项目版权归 SideCloudGroup 所有。

## 平台功能

- **多机器人管理**：通过母机器人登录，按用户设置托管配额、邀请码和账户状态。每个转发机器人使用独立的数据库、缓存和垃圾词表。
- **消息管理**：支持话题群绑定、访客备注、封禁、内容权限、关键词过滤、自动回复、快捷模板和广播。
- **人机验证**：支持数学题、按钮、表情、自定义问答、贴纸和 TGuard。可组合启用并设置验证有效期。
- **数据迁移**：支持导入原版单机数据、下载单机器人或整站加密备份，以及恢复到新平台。

## 单文件一键部署（推荐）

下载 [docker-compose.oneclick.yml](docker-compose.oneclick.yml)，放进服务器的空目录。使用 Docker Compose v2.20 或更高版本，将域名解析到服务器并开放 TCP 80 和 443 端口。平台使用预构建镜像，Caddy 自动申请和续期 HTTPS 证书。

如果镜像是私有的，先执行 `docker login ghcr.io -u 你的GitHub用户名`。在密码提示处粘贴具有 `read:packages` 权限的 GitHub 经典个人访问令牌。账号需要有该镜像的读取权限。

将下面的域名改成自己的域名，在文件所在目录执行：

```sh
PUBLIC_HOSTNAME=bot.example.com docker compose -f docker-compose.oneclick.yml up -d --wait
```

首次启动后，执行 `sudo cat ./keys/initial-admin-password` 查看随机密码，用 `admin` 登录自己的 HTTPS 地址，再到“个人中心”更改密码。需要母机器人时，按[配置和更新说明](docs/README_MULTIUSER.md#单文件部署)填写 `MASTER_BOT_TOKEN`。

保留启动目录中的 `data/` 和 `keys/`。迁移时需要原 `keys/master.key` 解密机器人 Token。

## 使用源码构建部署

准备好 Docker、Compose 和指向服务器的域名，确保服务器可接收 80 和 443 端口的请求。在项目根目录复制配置模板：

```sh
cp .env.example .env
```

在 Windows PowerShell 中使用 `Copy-Item .env.example .env`。

1. 在 `.env` 中填写 `PUBLIC_HOSTNAME`、`PUBLIC_BASE_URL` 和证书联系邮箱 `CADDY_EMAIL`。前两项分别使用域名和带 `https://` 的完整地址。
2. 分别生成 `MASTER_ENCRYPTION_KEY` 和 `JWT_SECRET_KEY`。下方命令每次生成一项，请执行两次，分别保存结果。妥善保管主加密密钥，整站恢复时需要使用原密钥。
3. 首次启动前设置 `ADMIN_INIT_USERNAME` 和 `ADMIN_INIT_PASSWORD`。需要 Telegram 登录时，配置独立的母机器人 `MASTER_BOT_TOKEN`，并在 [BotFather](https://t.me/BotFather) 绑定登录域名。

```sh
python -c "import secrets; print(secrets.token_hex(32))"
```

启动平台和 Caddy：

```sh
docker compose up -d --build
```

打开配置好的 HTTPS 地址，使用管理员账号登录，在“接入机器人”中添加转发机器人并绑定启用了话题的超级群组。请授予机器人管理话题和删除消息的权限。

## 文档

- [部署、母机器人设置与用户管理](docs/README_MULTIUSER.md)
- [人机验证配置](docs/README_MULTIUSER.md#设置人机验证) · [备份、恢复与迁移](docs/README_MULTIUSER.md#备份与迁移)
- [单机版迁移](docs/README_MULTIUSER.md#从单机版迁移) · [本地测试](docs/README_MULTIUSER.md#本地回归和-webhook-压测)
- [原版使用说明](docs/README.md) · [Original English README](docs/README_en.md)
