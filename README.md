# BetterForward Platform

BetterForward Platform 是一个可自行部署的 Telegram 双向私信转发平台。访客给机器人发私信，接待人员可以在控制台直接回复，也可以绑定 Telegram 话题群同步处理。访客无需入群。

本项目基于 [SideCloudGroup/BetterForward](https://github.com/SideCloudGroup/BetterForward) 二次开发，保留原有的转发引擎和群内命令。多个用户可以通过 Web 控制台或 Telegram Mini App 管理各自的机器人，每个机器人都有独立的数据库、缓存和垃圾词表。

[一键部署](#一键部署) · [接入 Telegram](#接入-telegram) · [源码部署](#源码部署) · [更新与备份](#更新与备份) · [完整使用手册](docs/README_MULTIUSER.md)

> [!IMPORTANT]
> **打开控制台**：直接访问 `http://服务器公网IP:8080`，用账号密码登录。
>
> **接收 Telegram 消息**：Webhook 和 Mini App 需要公网 HTTPS。请自行配置反向代理，平台只提供 HTTP 服务。

## beta 版收件箱

在 `beta` 分支按[源码部署](#源码部署)构建。`latest` 镜像跟随 `main` 分支。新接入时选择「启用面板收件」即可免建群使用。已绑群的机器人可直接在「机器人详情 → 收件箱」查看升级后收到的消息。收件箱保存聊天原文、译文和媒体引用，备份时一并导出。

[收件箱、拦截与访客主页](docs/README_MULTIUSER.md#收件箱与接待设置) · [滑块与 Turnstile](docs/README_MULTIUSER.md#设置人机验证)

## 一键部署

支持 Linux AMD64 和 ARM64。安装 Docker 和 Docker Compose v2.20 或更高版本后，在空目录中将下面的配置保存为 [docker-compose.oneclick.yml](docker-compose.oneclick.yml)。使用服务器管理面板时，可直接复制到 Compose 编辑器。

```yaml
# 在文件所在目录执行：docker compose -f docker-compose.oneclick.yml up -d --wait
# 打开 http://服务器IP:8080，账号 admin，首次生成的密码在 ./keys/initial-admin-password。
# Telegram Webhook 和 Mini App 需要公网 HTTPS。请自行反向代理到平台端口，
# 在 .env 中设置 PUBLIC_BASE_URL=https://bot.example.com 后重新执行启动命令。
name: betterforward-oneclick

services:
  betterforward-platform:
    image: "${BF_IMAGE:-ghcr.io/qcgz10086/betterforward-platform:latest}"
    restart: unless-stopped
    ports:
      - "${WEB_PORT:-8080}:8080"
    environment:
      PUBLIC_BASE_URL: "${PUBLIC_BASE_URL:-}"
      MASTER_BOT_TOKEN: "${MASTER_BOT_TOKEN:-}"
      AI_BASE_URLS: "${AI_BASE_URLS:-}"
      TURNSTILE_SITE_KEY: "${TURNSTILE_SITE_KEY:-}"
      TURNSTILE_SECRET_KEY: "${TURNSTILE_SECRET_KEY:-}"
      ADMIN_INIT_USERNAME: "${ADMIN_INIT_USERNAME:-admin}"
      ADMIN_INIT_PASSWORD: "${ADMIN_INIT_PASSWORD:-}"
      DEFAULT_REGISTRATION_MODE: "invite_only"
      DATA_DIR: /app/data
      BF_SECRETS_DIR: /run/betterforward-keys
    volumes:
      - ./data:/app/data
      - ./keys:/run/betterforward-keys
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/auth/public-config', timeout=4).close()"]
      interval: 15s
      timeout: 6s
      retries: 5
      start_period: 45s
    logging:
      driver: json-file
      options:
        max-size: "8m"
        max-file: "3"
```

### 拉取镜像并启动

在文件所在目录执行以下命令。Docker 会自动拉取公开镜像，无需登录 GitHub。

```sh
docker compose -f docker-compose.oneclick.yml up -d --wait
```

平台只启动一个容器，默认映射 `8080:8080`。公网直连时，请在服务器防火墙和云安全组放行 TCP `8080`。

**更换端口**：在同目录的 `.env` 中写入 `WEB_PORT=18080`，重新执行启动命令。此后放行并访问 `18080`，容器内部仍使用 `8080`。

### 首次登录

打开 `http://服务器公网IP:8080`，默认账号为 `admin`。首次启动会生成随机密码，在服务器上执行以下命令查看：

```sh
sudo cat ./keys/initial-admin-password
```

登录后在「个人中心」修改密码。`initial-admin-password` 只记录初始密码，改密后可删除该文件。请保留 `keys/` 中的其余密钥。

## 接入 Telegram

**双向转发只需要一个转发机器人。** 如果还想让用户从 Telegram 登录控制台、打开 Mini App 或通过 Telegram 邀请链接注册，再单独创建一个[母机器人](docs/README_MULTIUSER.md#母机器人配置)。

### 配置 HTTPS 反向代理

将域名解析到你的反向代理，配置有效的 HTTPS 证书。以下示例假设代理直接运行在平台所在的宿主机上：

| 配置项 | 示例 |
| --- | --- |
| 公网入口 | `https://bot.example.com` |
| 反向代理目标 | `http://127.0.0.1:8080` |
| 部署目录的 `.env` | `PUBLIC_BASE_URL=https://bot.example.com` |

把示例域名换成自己的域名。代理应转发整个站点，包括 `/webhook/`，并保留请求头。若修改了 `WEB_PORT`，代理目标端口也要同步修改。代理运行在其他容器或服务器上时，参阅[反向代理配置](docs/README_MULTIUSER.md#配置-telegram-反向代理)。

需要母机器人时，在同一份 `.env` 中设置 `MASTER_BOT_TOKEN`。保存后重新执行以下命令，让配置生效：

```sh
docker compose -f docker-compose.oneclick.yml up -d --wait
```

### 选择收件方式并测试

1. 在 [@BotFather](https://t.me/BotFather) 创建转发机器人。如需群内转发，准备一个超级群组，在群设置中开启「话题」。
2. 通过配置好的 HTTPS 地址登录控制台，点击「接入机器人」，粘贴转发机器人的 Token，选择语言。
3. 仅在面板接待时选择「启用面板收件」。需要群内转发时，按向导将机器人加入群组，授予「管理话题」和「删除消息」权限。检测到群组后点击「确认绑定」，也可以手动输入群 ID。
4. 私聊机器人，发送一条普通消息，例如「你好」。如果出现验证题，按提示完成验证。在收件箱或群话题里回复「已收到」，回到私聊确认收到这条回复。

## 日常管理

| 要做什么 | 从哪里开始 |
| --- | --- |
| 邀请用户、设置每人可托管的机器人数量 | [用户管理、邀请码与注册策略](docs/README_MULTIUSER.md#管理用户和注册策略) |
| 设置滑块、Turnstile 等验证方式 | [人机验证与有效期](docs/README_MULTIUSER.md#设置人机验证) |
| 配置自动回复、快捷模板、垃圾词或广播 | [消息与访客管理](docs/README_MULTIUSER.md#配置回复垃圾词和广播) |
| 为机器人开启 AI 防广告、双向翻译或测试模型连接 | [AI 防广告与翻译](docs/README_MULTIUSER.md#ai-防广告与翻译) |
| 更换 Token、切换话题群或排查 Webhook | [连接设置与恢复转发](docs/README_MULTIUSER.md#更新连接和恢复转发) |
| 导入原版机器人的数据库和垃圾词表 | [从单机版迁移](docs/README_MULTIUSER.md#从单机版迁移) |

## 更新与备份

单文件部署在原目录执行以下命令更新镜像。保留 `data/`、`keys/` 和自建的 `.env`。从内置 Caddy 的旧版升级时，先按[旧版升级说明](docs/README_MULTIUSER.md#单文件部署)迁移反向代理。

```sh
docker compose -f docker-compose.oneclick.yml up -d --pull always --wait
```

| 迁移范围 | 在控制台下载加密备份 | 恢复时另需准备 |
| --- | --- | --- |
| [一个机器人](docs/README_MULTIUSER.md#迁移一个机器人) | 机器人详情 → 基础与欢迎语 → 机器人备份与迁移 | 备份密码、同一机器人当前的 Token |
| [整个站点](docs/README_MULTIUSER.md#迁移整个站点) | 系统设置 → 整站备份与迁移 | 备份密码、原站密钥及部署配置 |

**整站备份不包含解密机器人 Token 的主密钥。** 单文件部署请另存 `keys/` 和自建的 `.env`，源码部署请另存包含 `MASTER_ENCRYPTION_KEY` 的 `.env`。备份密码与 `.bfb` 文件分开保管。

## 源码部署

使用仓库中的 [docker-compose.yml](docker-compose.yml) 在本机构建镜像。先在项目根目录复制[环境变量模板](.env.example)：

```sh
cp .env.example .env
```

在 Windows PowerShell 中使用 `Copy-Item .env.example .env`。执行下面的命令两次，将两个不同的结果分别填入 `MASTER_ENCRYPTION_KEY` 和 `JWT_SECRET_KEY`：

```sh
python -c "import secrets; print(secrets.token_hex(32))"
```

在 `.env` 中填写管理员账号 `ADMIN_INIT_USERNAME` 和初始密码 `ADMIN_INIT_PASSWORD`。接入 Telegram 时，按[反向代理说明](#配置-https-反向代理)设置 `PUBLIC_BASE_URL`。在 `beta` 分支执行以下命令，写入供版本检查使用的提交号并启动服务。

```sh
docker compose build --build-arg VERSION=beta-$(git rev-parse --short=12 HEAD)
docker compose up -d
```

登录控制台后[选择收件方式并测试](#选择收件方式并测试)。后续修改 `.env` 后，在项目根目录执行 `docker compose up -d`。

## 原项目与许可

原项目：[SideCloudGroup/BetterForward](https://github.com/SideCloudGroup/BetterForward) · [Original English README](docs/README_en.md)

Copyright © 2024 SideCloudGroup · [MIT License](LICENSE)
