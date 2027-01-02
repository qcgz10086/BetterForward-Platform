# BetterForward 多用户托管平台

BetterForward Platform 为多个 Telegram Bot 提供同源 Web 控制台和 Telegram Mini App。每个托管 Bot 使用独立的 storage.db、缓存目录和垃圾词文件，平台账户与 Bot 元数据存放在中心 platform.db。运行时只需要一个 Python 容器和本地磁盘，不依赖 PostgreSQL、MySQL、Redis 或 Celery。

## 单文件部署

在服务器上安装 Docker 和 Compose v2.20 或更高版本。在空目录中将下面的配置保存为 [docker-compose.oneclick.yml](../docker-compose.oneclick.yml)，或直接粘贴到管理面板的 Compose 编辑器。默认镜像支持匿名拉取。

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

**快速启动**

在文件所在目录执行以下命令，启动平台并查看初始管理员密码。

```sh
docker compose -f docker-compose.oneclick.yml up -d --wait
sudo cat ./keys/initial-admin-password
```

在服务器防火墙和云安全组放行 TCP `8080`，打开 `http://服务器公网IP:8080`，用 `admin` 和上面显示的初始密码登录。改密后可删除 `keys/initial-admin-password`。重建容器会保留当前密码。

**Telegram Webhook 和 Mini App 需要公网 HTTPS，请先[自行配置反向代理](#配置-telegram-反向代理)。**

**自定义配置**

在面板中设置环境变量，或在部署目录创建仅自己可读的 `.env` 文件。修改配置后，执行表格下方的命令更新容器。

| 变量 | 用途 |
| --- | --- |
| `WEB_PORT` | 外部 HTTP 端口，默认 `8080`。例如填 `18080`，访问 `http://服务器公网IP:18080`。容器内端口固定为 `8080`。 |
| `PUBLIC_BASE_URL` | 仅访问控制台时留空。接入 Telegram 时填写反向代理的公网 HTTPS 地址，例如 `https://bot.example.com`。 |
| `MASTER_BOT_TOKEN` | 可选。配好 HTTPS 后填入母机器人的 Token，启用 Telegram 登录、菜单和通知。转发机器人在控制台单独接入。 |
| `TURNSTILE_SITE_KEY` 和 `TURNSTILE_SECRET_KEY` | Cloudflare Turnstile 站点密钥与服务端密钥。使用该验证方式时填写。 |
| `AI_BASE_URLS` | 可选。用英文逗号分隔站长信任的 HTTPS OpenAI 兼容服务根地址，供控制台选择。 |
| `ADMIN_INIT_USERNAME` | 初始管理员账号，默认 `admin`。 |
| `ADMIN_INIT_PASSWORD` | 仅首次创建账户使用。留空自动生成，手动设置时不会生成密码文件。 |
| `BF_IMAGE` | 可选。可固定为仓库镜像的完整提交编号标签，或改用自己的镜像。 |

```sh
docker compose -f docker-compose.oneclick.yml up -d --pull always --wait
```

**从旧版升级：** 如果原来由内置 Caddy 提供 HTTPS，先准备好自己的反向代理和 `PUBLIC_BASE_URL`。在原部署目录替换 YML，确认项目名相同，执行上面的更新命令时追加 `--remove-orphans`，移除原项目的旧代理容器并释放其端口。使用原 `data/` 和 `keys/` 目录。

**数据与恢复：** 数据库保存在 `./data`。首次启动自动生成 `./keys/master.key` 和 `./keys/jwt.key`，分别用于机器人 Token 加密和登录签名。单独备份 `keys/` 及自建的 `.env`，整站备份文件不含这些密钥。使用已有数据库时，先放回原密钥再启动。除部署方式注明的差异外，以下机器人设置和控制台操作通用。

## 配置 Telegram 反向代理

1. 将域名解析到自己的反向代理，在代理上配置有效的公网 HTTPS 证书。推荐使用标准 HTTPS 端口 443。平台容器继续提供 HTTP 服务。
2. 将该域名的整个站点转发到 `http://127.0.0.1:8080`（代理运行在同一宿主机的示例）。如果修改了 `WEB_PORT`，请使用对应端口；代理在其他机器或容器内时，改用代理能访问的平台地址。保留原路径、请求方法和请求头，特别是 `/webhook/` 和 `X-Telegram-Bot-Api-Secret-Token`。不要给 Webhook 路径附加登录验证。需要网页恢复备份时，将代理上传上限设为至少 132 MiB。
3. 在部署目录的 `.env` 或面板环境变量设置 `PUBLIC_BASE_URL=https://bot.example.com`，换成自己的公网地址，不附加路径。单文件版执行 `docker compose -f docker-compose.oneclick.yml up -d --wait`，源码版执行 `docker compose up -d`。更改环境变量后需要重建容器，单纯重启不会应用新值。
4. 打开自己的 HTTPS 地址，确认可登录后再填写机器人 Token。平台会注册 Webhook。测试另一套平台时使用独立的机器人，避免切走原站的消息。

## 源码部署环境变量

将 `.env.example` 复制为 `.env`，首次启动前设置两项独立密钥和管理员密码。

- `WEB_PORT`：宿主机发布的 HTTP 端口，默认 `8080`。
- `PUBLIC_BASE_URL`：使用 Telegram 时填写外部反向代理的公网 HTTPS 地址。仅使用网页账号管理平台时可留空。
- MASTER_ENCRYPTION_KEY：用于 AES-256-GCM 加密托管 Bot Token。
- JWT_SECRET_KEY：用于签发平台登录令牌。
- `MASTER_BOT_TOKEN` 可留空。配好 HTTPS 和母机器人后可使用 Mini App 登录、Telegram Login Widget、邀请码深链和异常通知。母机器人和转发机器人需要各自独立的 Token。
- `AI_BASE_URLS` 可添加兼容 AI 服务地址，多个 HTTPS 地址以英文逗号分隔。
- `TURNSTILE_SITE_KEY` 和 `TURNSTILE_SECRET_KEY` 用于 Cloudflare Turnstile 验证。
- DATA_DIR：平台持久化目录。容器部署时默认使用 /app/data。
- ADMIN_INIT_USERNAME 与 ADMIN_INIT_PASSWORD：首次初始化空数据库时创建的超级管理员。
- DEFAULT_REGISTRATION_MODE：invite_only、open 或 closed。
- DEFAULT_MAX_BOTS_PER_USER：普通用户初始托管 Bot 数量上限。
- DISPATCHER_WORKERS：所有托管 Bot 共用的 Update 工作线程数量。

启动后，中心数据库位于 DATA_DIR/platform.db，租户文件位于 DATA_DIR/tenants/bot_{id}/。

存放备份时，请单独保管原有的 `MASTER_ENCRYPTION_KEY`。恢复数据卷后，平台需要这把密钥解密已保存的机器人 Token。

## 母机器人配置

在 @BotFather 中按以下步骤配置母机器人。

1. 创建或选择母机器人，复制 Token 写入 MASTER_BOT_TOKEN。
2. 在 @BotFather 小程序选择母机器人，打开“Login Widget → Allowed URLs”，添加网站的 HTTPS 地址，例如 `https://bf.example.com`。使用旧版命令 `/setdomain` 时只填写域名。迁移域名后同步更新此处。新地址生效前，登录页会提供打开母机器人的入口；绑定后等待一分钟，再刷新登录页。
3. 部署后确认 PUBLIC_BASE_URL 使用 HTTPS。平台会自动设置母机器人 Webhook、默认菜单按钮和 /start 控制台按钮。

平台管理员在“邀请码”页面设置使用次数和到期时间。到期时间按当前设备时区填写和显示。打开邀请链接后，母机器人会把邀请码带入 Mini App 注册流程。邀请码用完、撤销或过期后，首次登录的用户可重新填写。撤销不影响已注册账户。

## 管理用户和注册策略

管理员可以在“用户管理”中创建账户、调整角色和托管数量上限、重置网页登录密码。停用账户会暂停名下机器人，重新启用时，原先手动暂停的机器人仍保持暂停。删除账户需要输入用户 ID 确认，平台会先移除该账户名下的机器人及其本地数据。

“系统设置”展示运行状态和等待处理的消息数。在这里可修改注册模式和新用户的默认托管数量上限。调整已有账户的配额请使用“用户管理”。

## 从源码使用 Docker Compose 部署

Windows PowerShell：

    Copy-Item .env.example .env
    # 编辑 .env，填写密钥和管理员密码，按需修改 WEB_PORT
    docker compose up -d --build

打开 `http://服务器公网IP:8080` 访问控制台。接入 Telegram 前请先[配置 HTTPS 反向代理](#配置-telegram-反向代理)。查看运行状态：

    docker compose logs -f betterforward-platform

同一数据卷使用一个平台实例和一个 Uvicorn 工作进程。机器人实例、消息队列和广播进度保存在进程内。调整并发处理能力时，修改 `DISPATCHER_WORKERS`。

## 接入托管 Bot

登录 Web 控制台或从母机器人打开 Mini App，进入“接入机器人”：

1. 粘贴 BotFather 生成的 Bot Token，并选择机器人语言。
2. 选择「启用面板收件」即可开始接待。需要群内转发时，点击自动入群链接，把 Bot 加入已开启话题的超级群组，并授予管理话题和删除消息权限。
3. 如需群内转发，在检测到的群卡片上确认绑定。平台会设置 Webhook 并启动租户实例。

也可以在向导中手动填写 -100... 群组 ID。Bot Token 在平台数据库中始终以 AES-256-GCM 密文保存，API 只返回脱敏 Token。

更换话题群时，平台会在该机器人的 `storage.db` 中按群保留访客话题、备注、消息对应关系和垃圾话题编号。切回原群后会恢复这些记录。访客列表和广播收件人取自当前群的话题记录。切换群组会清空该机器人的临时缓存。

## 收件箱与接待设置

打开「机器人详情 → 收件箱」。原有群组继续转发，未绑定的机器人可在向导中选择仅面板收件。在「连接 · 备份 · 维护 → 连接设置」可切换收件方式。面板模式和不同群各有独立会话，切回可查看原记录。

- **收件与回复**　选中访客可发送文字或单张 JPEG、PNG 图片。文字回复沿用 AI 翻译设置。面板回复直接发往访客私聊。群内回复和快捷模板也会写入收件箱。普通私信无法同步到话题群时，收件箱会标出同步失败，仍可在面板直接回复。打开收件箱时每 5 秒刷新，可按访客名称、ID、备注或昵称筛选。
- **待回复**　勾选「只看待回复」。在面板开始输入文字或选择图片后，访客新发来的消息会保留待回复标记。群内回复和快捷模板按机器人开始处理回复时的会话记录计算。自动回复和发送失败都不会清除标记。绑定话题群内回复成功后，收件箱同步更新侧栏待回复数量，保留双方聊天记录。
- **全部已读**　点击「全部已读」清除当前机器人、当前收件范围的待回复标记，包括筛选外和其他分页的会话。聊天记录、拦截箱和其他机器人不受影响。后续新消息仍计入待回复。
- **搜索与归档**　在全部记录或单个会话里搜索正文、译文和网址。「图片」和「链接」可按类型查找。平台保存 Telegram 文件标识，查看时向 Telegram 获取原文件，面板收发的单个图片或下载的附件上限为 10 MiB。原文件是否仍可获取取决于 Telegram。升级前的聊天原文无法回填。
- **拦截箱**　展示被关键词、本地模型或 AI 拦截的消息。拦截内容仅保存在面板拦截箱，不会同步到话题群或接待私聊。点击「放行」将当前版本送回正常会话，已绑群时同步到话题。放行新消息时若话题投递失败，记录留在拦截箱，可在恢复后重试。放行只适用于该条消息，保留访客封禁和内容权限限制。编辑过的消息需按新内容复核。「确认广告并移除」会移出拦截箱，同时记作广告样本。

在「接待与主页」保存以下设置。首次使用时接待状态为在线，公开主页默认关闭。多个页面同时保存时，系统会合并不同项目的修改。同一项目出现冲突时，会保留当前输入并提示重新读取。

- **接待状态**　选择在线、忙碌或离线。忙碌和离线各有独立文案，默认对同一访客每 30 分钟回复一次。已有自动回复规则优先。
- **公开主页**　配置标题、介绍、接待时间、按钮和主题色。发布后可分享主页链接，访客也可通过 /start 打开。停用后恢复默认欢迎语。
- **访客个人主页**　访客首次正常收件后可私聊发送 /profile，使用 5 分钟有效的专属链接编辑昵称、介绍和主题色。仅最新的链接有效，保存一次后失效。个人资料仅向本人及接待人员展示，可在对话顶栏展开查看。

平台管理员可在「系统设置 → 检查版本」手动查询 GitHub 的 `main` 分支。公开镜像已写入提交号。源码构建时传入 `--build-arg VERSION=$(git rev-parse --short=12 HEAD)` 可比较提交号。以 `beta-` 开头的版本会查询 `beta` 分支。版本为 dev 时仅显示最新提交。检查不会触发部署。

## 更新连接和恢复转发

打开机器人详情页的“连接 · 备份 · 维护”，展开“连接设置”。可更换同一机器人的 Token、语言、话题群或 Telegram API 地址。Token 留空会保留原值。接入过程中如注册 Webhook 失败，也可直接在向导中修改连接设置。

保存后，运行中的机器人会先处理已入队的消息，再加载新配置。暂停中的机器人会保持暂停。重载期间收到的新消息会返回 HTTP 503，供 Telegram 重试。平台按机器人和更新编号去重。排队和处理中的记录会一直保留到处理结束，另保留最近完成的 10,000 条记录。进程重启后重新计数。

在“连接 · 备份 · 维护”的“维护与移除”中可移除机器人。移除托管需要输入机器人用户名。平台会先核对 Webhook 地址，只注销仍指向本机器人接收地址的 Webhook，再删除本平台保存的该机器人数据。尚未绑定话题群的机器人也可在接入向导中移除。

## 设置人机验证

进入机器人详情 → **人机验证**，勾选需要的方式，填写下方出现的配置，点击“保存设置”。首次使用可先选“数学题”，有效天数填 7。多选时，每次从已启用的方式中随机抽一种。取消全部勾选并保存即可关闭验证。

| 方式 | 配置步骤 | 访客操作 |
| --- | --- | --- |
| 数学题 | 直接勾选，机器人自动选择两个 1～10 的整数 | 看到 `3 + 5 = ?` 时直接回复 `8` |
| 点击按钮 | 直接勾选 | 点击消息下方的“点击验证” |
| 表情匹配 | 直接勾选 | 从 6 个表情中选出与题目相同的一个 |
| 自定义问答 | 点击“添加问题”，填写 1～10 道题，每个可接受的答案单独一行。例如“一年有几个月？”可填“12”和“十二”两行 | 随机抽一道，答中任一答案即可，忽略首尾空格和英文大小写 |
| 贴纸验证 | 默认接受任意贴纸。指定贴纸时按下文录入，再选择“匹配指定贴纸” | 发一张 Telegram 贴纸，或发回机器人展示的那张贴纸 |
| 自托管滑块 | 配置站点 HTTPS 后勾选 | 打开验证页，将白色拼块对齐缺口后确认 |
| Cloudflare Turnstile | 按下方步骤配置站点密钥，再勾选 | 打开验证页，按 Cloudflare 提示操作 |
| TGuard 网页验证 | 填写 TGuard 服务根地址和 API 密钥，先点“保存 TGuard 连接”，再保存验证设置。根地址例如 `https://guard.example.com`，无需加 `/api` | 打开验证页，完成后返回对话，如未自动通过，点“确认验证” |

**网页验证**　滑块由本站生成和核对。使用 Turnstile 时，在 [Cloudflare 控制台](https://dash.cloudflare.com/) 创建 Turnstile 组件，添加平台 HTTPS 域名。在部署目录的 `.env` 设置 `TURNSTILE_SITE_KEY` 与 `TURNSTILE_SECRET_KEY` 后重建容器。服务端使用 Cloudflare Siteverify 核对站点域名、操作和本次挑战标识。两种网页验证均限时 5 分钟，每题最多尝试 3 次。验证成功后自动补发缓存中的消息。网页验证链接过期或机器人重启后，请重新发送私信获取新链接。

**录入指定贴纸：** 在话题群主聊天发送 `/help`，打开“验证码设置 → 配置贴纸验证 → 设置目标贴纸”，按提示发一张贴纸。回到控制台选“匹配指定贴纸”，点“读取目标贴纸”并保存。手动填写时，`file_id` 用于本机器人发送示例，`file_unique_id` 用于核对答案，两者必须来自同一张贴纸。也可以全程使用群内菜单，录入目标后切换到匹配模式，返回并点选“贴纸验证”。群内开关立即生效。

**有效期与测试：** 有效期填 0～36500 的整数，0 表示永久有效，7 表示通过后 7 天内免验证。调整天数后，已验证访客也按原验证时间重新计算。使用未验证账号发普通私信触发验证；`/start` 用于查看欢迎语。除 TGuard 外的题目限时 5 分钟，过期后重新发消息即可。停用某种方式或修改题库、目标贴纸、TGuard 连接后，对应的旧题失效，访客可再次发送私信获取新题。已验证的测试账号可在“访客与广播”中点“取消验证”后重测。

**多人编辑：** 控制台只保存修改过的项目。若题库、验证方式、目标贴纸或其他正在编辑的设置已在群内或另一页面更新，页面会保留当前输入并提示冲突。先复制要保留的内容，再点“重新读取设置”，核对后重新提交。TGuard 地址和密钥按一组核对。群内的旧删除按钮遇到已替换的题目时，会刷新题库。

## 备份与迁移

控制台下载的 `.bfb` 文件使用 AES-256-GCM 加密。密码为 10～256 个字符，请与文件分开保存；服务器不保存备份密码。日常备份可在线下载，SQLite 快照含已提交的 WAL 数据。备份保留验证记录、TGuard 连接配置、回复和权限规则、访客与消息映射、各群历史和垃圾词。备份还包含收件箱中的聊天原文、译文、拦截记录、访客资料、训练样本及媒体标识。请按私信数据保管。媒体文件本身、临时验证会话和正在执行的广播不在备份中。小程序无法直接保存文件时，点“在浏览器打开”登录后下载。

### 迁移一个机器人

1. 机器人所有者或管理员进入“连接 · 备份 · 维护 → 机器人备份与迁移”。正式切换时，先等广播和消息处理完，再暂停旧机器人，输入两次备份密码并点“下载加密备份”。暂停期间不转发新消息。尚未绑定群的机器人可在接入向导下载。
2. 在新平台用管理员账号打开“系统设置 → 恢复机器人备份”。选择启用中的归属用户，上传单机器人 `.bfb`，填写备份密码和同一机器人当前的 Bot Token。自定义 Telegram API 地址需要重新填写；留空使用官方 API。单个数据库上限 128 MiB，垃圾词文件上限 2 MiB，上传文件上限 131 MiB。
3. 点击“恢复并接管”。平台核对 Telegram 身份和原话题群权限，使用新站主密钥保存 Token，再注册 Webhook。已托管的机器人不会被覆盖。仅面板收件的机器人恢复后可以直接收件，等待绑定的机器人可在向导中选择收件方式。检查运行状态，在收件箱或原话题群确认一条私信和回复能双向送达。
4. 旧平台保持暂停，再次启动会把 Webhook 切回旧站。新站确认收发正常后，如需清理旧数据，先确认旧站已支持“仅注销仍指向此处的 Webhook”，再移除旧站的机器人副本。

### 迁移整个站点

如果备份期间新增、删除、暂停机器人，或更换 Token 等连接设置，平台在导出结束时会核对清单。收到变动提示后，请等修改完成再下载。

1. 管理员在“系统设置 → 整站备份与迁移”下载整站备份。文件包含平台账号、Telegram 绑定、邀请码、系统设置、加密后的托管 Bot Token 和全部机器人数据。单个数据库上限 8 GiB，每个垃圾词文件上限 2 MiB。平台库和各机器人库依次取快照，正式迁移时先暂停外部写入、等待队列清空，导出最后一份备份并停止旧服务。
2. 单独保管旧站 `.env`。新服务器使用相同版本的程序。源码版使用原 `MASTER_ENCRYPTION_KEY` 和 `JWT_SECRET_KEY`，单文件版将原 `keys/` 复制到新部署目录。恢复 Telegram 服务前，配置 HTTPS 反向代理、`PUBLIC_BASE_URL` 和原母机器人 Token。换域名时同步更新 DNS 和 BotFather 的登录域名。恢复命令会检查主密钥、数据库完整性、机器人身份和群绑定，只写入新的目标目录。
3. 在新服务器的项目目录新建 `migration` 文件夹，把整站备份放入并命名为 `platform.bfb`。Docker Compose 部署可执行以下命令，按提示输入备份密码：

    ```sh
    docker compose build betterforward-platform
    docker compose run --rm --no-deps -v "$PWD/migration:/migration" betterforward-platform python -m platform_app.backup /migration/platform.bfb /migration/restored-data
    ```

    单文件版请改用以下命令：

    ```sh
    docker compose -f docker-compose.oneclick.yml run --rm --no-deps -v "$PWD/migration:/migration" betterforward-platform python -m platform_app.backup /migration/platform.bfb /migration/restored-data
    ```

    直接运行 Python 时，先在当前进程环境中设置原 `MASTER_ENCRYPTION_KEY`，在项目根目录运行 `python -m platform_app.backup migration/platform.bfb migration/restored-data`。

4. 恢复成功后，将新机 Compose 文件中平台的挂载改为 `./migration/restored-data:/app/data`。单文件版运行 `docker compose -f docker-compose.oneclick.yml up -d --wait`，源码版运行 `docker compose up -d`。直接部署则将 `DATA_DIR` 指向恢复目录。确认用户可登录、机器人运行状态与原站一致、Webhook 指向新域名，再恢复流量。整站恢复会保留暂停状态，手动暂停过的机器人需要手动启动。

## 配置回复、垃圾词和广播

自动回复按机器人时区生效。开始和结束时间都留空表示全天生效，结束时间早于开始时间表示跨到次日。快捷模板按列表顺序编号，在访客话题发送 `/r 1` 使用第一条模板。删除模板后，后面的编号依次前移。

在「规则 · 访客 · 广播 → 媒体权限与垃圾词」中每行填写一个垃圾词，每次最多添加 5,000 行。匹配时忽略大小写，逗号按字面匹配。整批保存成功后生效。勾选多个词后点击「删除所选」，或点击「清空全部」，核对数量后确认删除。遇到文件读写错误，检查该机器人的 `spam_keywords.json`、目录权限和磁盘空间。文件使用 UTF-8 编码，包含字符串数组，例如 `{"keywords":["示例词"]}`。已有词表丢失时，请从备份找回原文件，再点“重新读取”或“重试启动”。

在“访客与广播”中可按访客 ID、备注、标签、验证和封禁状态筛选，并针对单个访客修改备注和内容权限。广播单独选择收件范围，列表筛选条件不会自动用于广播。标签按完整名称匹配并区分大小写。请在预览时核对人数、范围和消息格式。预览后若切换了话题群，旧页面提交时会提示重新确认。

群内与控制台共用广播队列，每台机器人同时只能执行一个广播任务。每次广播会跳过已封禁的访客，每名符合条件的访客只接收一次。群内生成新预览后，旧预览的确认和取消按钮即失效。

暂停、切群或重载会取消尚未发送的广播。可在“访客与广播”中刷新任务进度，查看已发送、失败和跳过的数量。重新提交广播前请核对收件人，已发送的消息不会撤回。

## AI 防广告与翻译

在「机器人详情 → AI 防广告与翻译」中，本地防广告和 AI 设置分别保存。点击「保存本地防广告」即可启用本地规则，无需配置密钥。

- **本地过滤**　可拦截陌生人的首条外链，或开启去混淆，在统一全半角、去除空格、标点和零宽字符后再匹配垃圾词。观察期为 0 至 10080 分钟，0 表示关闭。启用后，在首次正常收件前及之后的指定时间内，外链、@ 提及、转发和非文本内容进入拦截箱。
- **本地机器学习**　字符二元组朴素贝叶斯分类器使用内置中英文样本和当前收件箱最近 200 条人工标注，每条最多使用 512 字符。放行记为正常。在会话中可用「标为广告」或「标为正常」纠正分类。分数用于调节阈值，初始阈值为 95。模型在本机运行，未命中本地规则的消息继续按 AI 设置处理。

**配置 AI 服务**

1. 通过 HTTPS 登录控制台，点击 OpenAI、DeepSeek、OpenRouter 预设填入地址和模型，或直接输入兼容服务的公网 HTTPS 根地址（如 `https://api.example.com/v1`）。平台会自动追加 `/chat/completions`，切换地址需重新填写密钥。填写服务商提供的模型 ID 和 API 密钥。模型需要支持 Chat Completions 和 JSON 对象输出。
2. 勾选「启用防广告」或「启用翻译」，也可以同时勾选。按需设置拦截分数和翻译语言。
3. 点击「测试连接」。系统只发送一条示例文本。启用翻译时，平台会选择与目标语言不同的示例，检查模型是否识别出原文语言，并返回与原文不同的非空译文。点击「保存 AI 设置」后，新消息立即使用新配置。

**防广告**

平台先检查垃圾词、首条外链和新访客观察期，再运行已启用的本地机器学习。命中广告时只存入拦截箱，不调用 AI 或翻译。编辑成广告时，群里保留修改前的内容。

开启本地机器学习后，普通纯文本的广告分数不超过 5 分、至少有 3 个已知字对且覆盖至少 80% 的不同字对时，跳过 AI 审核。超过 2048 个字符、带链接、@ 提及、转发标记或媒体的消息不会仅凭低分直接通过。未能确定的正文或说明文字交给已开启的 AI 评分，默认拦截阈值为 90 分。关闭本地机器学习时，本地规则未拦截的文本仍交给已开启的 AI。翻译单独生效。

在访客话题内可发送 `/ban` 或 `/unban`。群主和管理员也可以引用已转发的消息，或在主话题指定访客 ID。支持以当前群身份发言的匿名管理员。话题、引用和 ID 不一致时会取消操作。VPS 上的封禁按机器人生效。

**双向翻译**

管理员在群话题中看到原文和下方带 🌐 的译文，默认译为简体中文。原文和译文合计超出 Telegram 的单条消息或媒体说明长度限制时，机器人先发送原文，再以回复形式发送译文。译文分段发送中断时，已送达的部分仍可引用回复，原文不会重复转到群主聊天。人机验证通过后补发的消息也会先复制原文，再发送译文。如果访客已删除原消息，群里不会收到这条译文。

管理员在话题中直接回复时，访客也会收到原文和译文。回复语言可固定，也可自动跟随该访客最近一条成功转发且能识别语言的消息。编辑更早的消息只更新该条译文。语言缓存保留 30 天，没有记录时使用访客的 Telegram 界面语言。相同语言或无法确定目标语言时保留原文。普通文本和媒体说明支持编辑后重新翻译。广播、快捷模板和自动回复沿用配置的原文。

**数据与费用**

启用后，平台将需要处理的消息正文或媒体说明发送给所选服务，不上传媒体文件或会话历史。两项功能同时开启时，同一条访客消息合并为一次模型请求。服务商可能按量收费。

单个机器人最多同时处理两条消息的 AI 请求。单次请求总时限为 12 秒，响应正文上限为 256 KiB。超过这些限制或未取得有效检测结果时，平台按本地规则转发原文。

密钥使用平台主密钥加密后保存在平台库。密钥框留空会沿用已保存的密钥。切换服务需重新填写。要删除密钥，请关闭两项功能，勾选「保存时移除密钥」并保存。整站备份包含 AI 配置和密钥密文，单机器人备份恢复后需要重新配置 AI。

站长可在部署目录的 `.env` 中设置 `AI_BASE_URLS=https://gateway.example.com/v1`，多个可信 HTTPS 地址以英文逗号分隔。重新创建容器后，这些地址会作为额外预设显示。

## 绑定和解绑 Telegram

已有网页账户（包括初始超级管理员）可选择以下任一方式绑定。

- 在邀请注册模式下，打开母机器人的“控制台”，在邀请码页面点击“绑定已有账号”。核对当前 Telegram 用户 ID，输入网页用户名和密码，点击“确认绑定并登录”。下次打开小程序会直接进入原账户。
- 在浏览器中使用网页账户登录，在“个人中心”通过 Telegram 登录组件完成绑定。该组件需要先在 BotFather 设置域名。

邀请码用于新建账户。每个 Telegram 账号只能绑定一个平台账户。解绑前请先设置网页登录用户名和密码，再输入当前密码确认解绑。解绑后使用原用户名和密码登录，直接通过 Telegram 登录将按平台注册策略处理。

## 从单机版迁移

先停止单机版轮询，使用 SQLite 备份命令生成包含已提交 WAL 数据的快照。在原单机版项目目录执行以下命令。

    sqlite3 ./data/storage.db ".backup './storage-snapshot.db'"

管理员打开“系统设置”中的“导入单机数据”，查找并选择归属用户，填写原机器人 Token、原群 ID 和语言，上传快照及可选的垃圾词文件。导入后查看机器人的运行状态。

也可以用管理员登录令牌调用 `POST /api/admin/import-legacy`，通过 `multipart/form-data` 上传以下字段。

| 字段 | 内容 |
| --- | --- |
| `owner_id` | 已启用的平台用户 ID |
| `token` | 原转发机器人 Token |
| `group_id` | 原话题群 ID，保留原群才能继续使用已有话题编号 |
| `language` | 可选，默认为 `zh_CN`，另可选 `en_US` 或 `ja_JP` |
| `database` | SQLite 快照文件，最大 128 MiB |
| `keywords` | 可选的 `spam_keywords.json`，最大 2 MiB |

导入流程包含以下步骤。

1. 校验 SQLite 文件完整性和 BetterForward 必要表。
2. 使用原版 db_migrate 目录升级到当前数据库版本。
3. 将库复制到新租户目录，保留 topics、messages、settings、访客状态和自动回复。
4. 导入租户垃圾词文件并设置 Webhook。

导入完成后，旧的访客话题映射仍使用原有的 thread_id，可直接继续接收消息。

## 单机 CLI 兼容入口

原版启动方式仍可使用：

    $env:TOKEN = '123456789:AA...'
    $env:GROUP_ID = '-1001234567890'
    .venv/Scripts/python.exe main.py -language zh_CN

直接运行平台服务时，先将配置写入环境变量，或使用 Uvicorn 加载项目根目录的 `.env` 文件。

    .venv/Scripts/python.exe -m uvicorn platform_app.main:app --env-file .env --host 127.0.0.1 --port 8080

## 本地回归和 Webhook 压测

在项目根目录用 PowerShell 执行下列命令。需要 Python 3.13、Node.js 22 及已创建的 `.venv` 虚拟环境。

    .venv/Scripts/python.exe -m pip install -r requirements-dev.txt
    npm.cmd --prefix web ci
    npm.cmd --prefix web run build
    .venv/Scripts/python.exe -m pytest -v
    .venv/Scripts/python.exe -m tests.webhook_smoke --strict

压测使用本机回环地址、独立临时目录和模拟 Telegram 接口。默认启动 50 个机器人和 12 个共享工作线程，用 4 个并发客户端向每个机器人发送 20 条私信、5 次重投和 1 条话题回复。脚本检查首页、登录、静态资源、消息顺序、重复投递、语言、收件人、数据库映射和收发计数。

例如，下面的命令用 8 个并发客户端向 96 个机器人发起 4,896 次请求。调整 `--workers` 可对比不同的 `DISPATCHER_WORKERS` 设置。

    .venv/Scripts/python.exe -m tests.webhook_smoke --bots 96 --clients 8 --messages 40 --workers 8 --strict

`Queue drain` 表示客户端收到这一批全部 HTTP 响应后，还需等多久才完成该批转发。分别统计私信和话题回复。选择工作线程数时，一起对比响应时间和队列清空时间。

`Round trip` 包含本机 HTTP 往返时间。`Body to response start` 从收齐请求体计到开始发送响应。`Full ASGI response` 从应用收到请求计到发完响应体。每项输出第 95 百分位、最大值和超过 10 毫秒的次数。开启 `--strict` 后，任何一次完整 ASGI 响应超过 10 毫秒，脚本都会以非零状态退出。
