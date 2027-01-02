# BetterForward Cloudflare 版

基于 BetterForward Platform v1.0.0，构建版本为 `1.0.0-cf.3`。一个 Worker 提供 Web 控制台、Telegram Mini App、管理 API 和 Webhook。D1 按账号、机器人和收件范围组织数据。部署完成后即可关闭本机。

[网页极简部署](#网页极简部署) · [命令行部署](#首次部署) · [配置与接入](#配置与接入) · [免费版用量](#免费版用量) · [升级](#升级) · [备份与恢复](#备份与恢复) · [迁移原版数据](#迁移原版数据)

## 网页极简部署

新站可以从 GitHub 导入 [Cloudflare Workers](https://dash.cloudflare.com/)，全程在浏览器操作。部署时会创建或关联 D1 数据库并建表。已有站点请看[升级](#升级)，使用原来的数据库和密钥。

### 1. 准备代码和两个密钥

- **推荐直接 Fork**　打开 [Fork 页面](https://github.com/qcgz10086/BetterForward-Platform/fork)，保留默认的 **Copy the main branch only**，点击 **Create fork**。`main` 已包含 `cloudflare/` 和 `web/`。仓库所有者可以直接连接原仓库。
- **使用网页部署包**　解压 `betterforward-cloudflare-1.0.0-cf.3-web.zip`，在 [GitHub 新建空白私有仓库](https://github.com/new)，选择「上传已有文件」或 **Add file → Upload files**。把解压目录里的文件和文件夹一起拖入，保留子目录结构，提交后确认首页能看到 `wrangler.jsonc`、`package.json`、`migrations/` 和 `web/`。不要直接上传 ZIP，也不要上传保存了真实凭据的 `.secrets.json`、`.env` 或 `.dev.vars`。

在 GitHub 打开 [scripts/credentials.html](scripts/credentials.html)，点击 **Download raw file**，用浏览器打开下载的文件。使用网页部署包时，直接双击解压后的同名文件。点击「生成两项凭据」，将两项分别保存到密码管理器。助手可以断网使用，关闭后无法找回凭据。

| 名称 | 类型 | 填入的值 |
| --- | --- | --- |
| `ADMIN_PASSWORD` | Secret | 用户 `admin` 的初始密码，16 至 256 个字符 |
| `TOKEN_KEY` | Secret | 32 个随机字节的标准 Base64，共 44 个字符，保留末尾的 `=`。用于加密机器人 Token、AI 密钥和校验 Webhook，升级和整站恢复时沿用 |

### 2. 导入 Cloudflare Workers

打开 [Workers & Pages](https://dash.cloudflare.com/?to=/:account/workers-and-pages)，选择 **Create application → GitHub**（部分界面显示 **Import a repository**），授权并选中自己的仓库。按下表填入构建设置，命令由 Cloudflare 执行。

| 配置项 | 新站填写内容 |
| --- | --- |
| Worker 名称 | `betterforward`，与 `wrangler.jsonc` 中的 `name` 一致 |
| 生产分支 | Fork 仓库选 `main`。独立包选择上传代码的分支 |
| Root directory | Fork 仓库填 `cloudflare`。独立包保留默认根目录 |
| Build command | `npm run build` |
| Deploy command | `npx wrangler deploy && npx wrangler d1 migrations apply DB --remote` |

**首次部署前核对同名资源。** 如果账号里已有其他站点使用 `betterforward` 或 `betterforward-db`，先在自己仓库的 `wrangler.jsonc` 修改 `name` 和 `database_name` 为未占用的名称，页面上同步修改 Worker 名。保留绑定名 `DB`。Wrangler 会复用同名数据库，迁移会写入其中。

点击 **Save and Deploy**，等构建日志显示迁移成功。首次自动生成的构建令牌可能缺少 D1 编辑权限，遇到权限错误按下方[常见问题](#常见问题)补充权限并重试。在 Worker 的 **Bindings** 中确认 `DB` 指向 `betterforward-db`。本版含 7 个迁移，重复部署只执行尚未应用的迁移。

### 3. 在 Worker 中填写密钥

进入刚创建的 Worker，打开 **Settings → Variables and Secrets → Add**。选择 **Secret**，逐项粘贴第一步保存的 `ADMIN_PASSWORD` 和 `TOKEN_KEY`，点击 **Deploy**。这两项供 Worker 运行时读取，填写位置在 Worker 设置下，避开 Build 的构建变量区域。保存后 Cloudflare 会隐藏值。

### 4. 登录并接入 Telegram

在 Worker 地址末尾加上 `/api/auth/public-config` 访问，返回的 JSON 中应有 `registration_mode`。新站默认为 `invite_only`，表示凭据格式校验通过且已读到 D1 平台配置。

打开 Worker 的 HTTPS 地址，用 `admin` 和初始密码登录。从 [@BotFather](https://t.me/BotFather) 发送 `/newbot` 创建机器人，或通过 `/mybots` 获取已有 Token。**接入已有机器人会把消息切换到本站，切换前先暂停旧服务。**

在控制台点击「接入机器人」，粘贴 Token 并选择「启用面板收件」。系统自动注册 Webhook。用访客账号私聊机器人发一条消息，在面板回复，确认访客收到了回复。需要 Telegram 私聊接待或话题群时，继续看[机器人与接待](#机器人与接待)。

### 常见问题

| 现象 | 处理方法 |
| --- | --- |
| 找不到 `package.json` 或 `wrangler.jsonc` | 将 Root directory 指向这两个文件所在目录，核对生产分支。完整仓库还需要同级的 `web/` 目录 |
| 部署提示 D1 没有权限或鉴权失败 | 在 Worker 的 Settings → Build 确认构建令牌名称。打开 [My Profile → API Tokens](https://dash.cloudflare.com/profile/api-tokens)，找到同名令牌，点击 Edit，保留原权限并为目标账号添加 Account → D1 → Edit。保存后回到构建记录点击 Retry build |
| 登录提示「请配置 D1、ADMIN_PASSWORD 和 TOKEN_KEY」 | 检查运行时 Secret 名称、密码长度、密钥末尾的 `=` 和 D1 的 `DB` 绑定，保存后重新打开 Worker 地址 |
| 页面能打开，登录报数据库错误 | 核对构建日志中第二条命令是否执行成功。若只填了 `npx wrangler deploy`，补齐上表的 Deploy command 后重试，保留已有密钥 |
| 部署后要改密码 | 登录后在个人资料修改。修改后 D1 中的密码优先，保留这两项 Worker Secrets |

参考 [RosePanel 极简部署](https://github.com/mango0114/rose-panel-bot#deploy)、[Workers Builds 配置](https://developers.cloudflare.com/workers/ci-cd/builds/configuration/)、[自动创建资源](https://developers.cloudflare.com/workers/wrangler/configuration/#automatic-provisioning)和 [Worker Secrets](https://developers.cloudflare.com/workers/configuration/secrets/)。

## 首次部署

以下为本地命令行方式。已完成网页部署的用户可直接看[配置与接入](#配置与接入)。

使用 Node.js 24、npm 和已启用 Workers、D1 的 Cloudflare 账号。独立包解压后进入含 `wrangler.jsonc` 的目录。使用完整仓库时进入 `cloudflare` 目录。Windows PowerShell 若限制脚本执行，可用 `npm.cmd` 和 `npx.cmd`。

1. 打开 `wrangler.jsonc`，确认 Worker 名 `betterforward` 和数据库名 `betterforward-db`。已有同名服务时为新站改名，保留绑定名 `DB`。升级已有站点请直接看[升级](#升级)。
2. 在终端运行下列命令。在浏览器完成授权，按 Wrangler 提示确认新建数据库和执行迁移。

```sh
npm ci
npx wrangler login
npm run setup
```

3. 等待数据库迁移完成，打开终端输出的 HTTPS 地址。初始用户名为 `admin`，密码取自本地 `.secrets.json` 的 `ADMIN_PASSWORD`。首次登录后可在个人资料中更改密码。改密后账号使用 D1 中的密码记录，修改初始密码变量不会覆盖已设置的密码。
4. 妥善备份 `.secrets.json` 和含 `database_id` 的 `wrangler.jsonc`。`TOKEN_KEY` 用于加密机器人 Token、AI 密钥和校验 Webhook，升级时必须沿用。密钥、备份和 D1 导出文件应单独保管。

`setup` 生成随机凭据，通过 Worker Secrets 部署，使用 [Wrangler 自动配置](https://developers.cloudflare.com/workers/wrangler/configuration/#automatic-provisioning) 创建 D1，再执行迁移。若首次部署中断且已生成 `.secrets.json`，沿用这份密钥，从失败步骤继续。

```sh
npm run build
npx wrangler deploy --secrets-file .secrets.json
npx wrangler d1 migrations apply DB --remote
```

如果数据库已创建但配置文件里没有 `database_id`，请在 Cloudflare 控制台核对 Worker 绑定，将数据库 ID 写入 `d1_databases[0]` 后再执行迁移。

## 配置与接入

先确定最终的公网 HTTPS 域名。**接入、重新启动或恢复机器人会将 Telegram Webhook 切换到本站，旧服务将停止接收该机器人的新消息。** 切换前先暂停旧服务。更换域名后，在新地址重新启用转发机器人并重新连接母机器人。

### 机器人与接待

1. 点击「接入机器人」，输入 @BotFather 提供的 Token，选择语言。每个转发机器人使用独立 Token。
2. 选择「启用面板收件」，即可在收件箱查看访客、回复文字或图片、插入模板、查看待回复消息，按内容、链接或图片查找记录。附件按 Telegram 文件标识读取，单个文件上限 10 MiB。
3. 如需 Telegram 私聊接待，在面板模式打开「连接 · 备份 · 维护 → 维护与移除」，生成绑定链接，用接待账号打开并点击「开始」。链接 5 分钟内有效且只能使用一次。引用机器人转来的消息即可回复对应访客。
4. 如需话题群接待，使用「同步到话题群」将机器人加入开启话题的超级群组，授予管理话题和删除消息权限，选择检测到的群或填写群 ID。群管理员在访客话题中直接回复，使用 `/help` 打开管理菜单。面板与每个话题群分别保留会话，切回可查看原记录。
5. 用另一个 Telegram 账号给机器人发私信，在网页和启用的接待渠道各回复一次，核对访客收到的内容、待回复状态和统计。

在访客专属话题内，群主或管理员（含以当前群身份发言的匿名管理员）可用 `/ban` 封禁访客，用 `/unban` 解除封禁。也可引用机器人已转发的访客消息，或在主话题发送 `/ban 访客ID`。目标不明确或与当前话题不一致时，机器人会提示并取消操作。封禁只对当前机器人和当前群的会话生效。

支持访客封禁与验证状态、备注、标签、独立消息权限、快捷模板、定时和正则自动回复。正则表达式使用 JavaScript 语法。机器人可设置时区、接待状态、忙碌与离线提示、公开主页。访客发送普通消息后可通过 `/profile` 编辑个人资料。

「人机验证」支持数学题、按钮、表情、问答、贴纸、自托管滑块、Turnstile 和 TGuard。多选时随机出题。验证成功后按原顺序处理缓存消息，最多 5 组、20 条。关键词、首条外链、观察期、文本归一化、本地分类和 AI 可用于过滤。拦截消息仅保存在面板拦截箱，不会复制到群聊或私聊接待账号。可在拦截箱人工标注或放行。旧垃圾话题的历史消息不受影响。

**防广告顺序**　先匹配垃圾词、首条外链和观察期规则，再运行已开启的本地机器学习。任一步命中广告就停止，不调用 AI 审核或翻译。开启本地机器学习后，广告分数不超过 5 分、至少有 3 个已知字对且覆盖至少 80% 不重复字对的纯文本可直接通过。含链接、@ 提及、转发标记或附件的消息，以及超过 2048 个字符的文本，不会仅凭低分直接通过。

其余有正文或说明文字的消息在开启 AI 防广告时交给 AI 评分。关闭本地机器学习时，未命中本地规则的文本仍交给已开启的 AI 审核。双向翻译独立生效，明确正常的消息可以只请求翻译，同时需要审核和翻译时合并为一次请求。

在「规则 · 访客 · 广播 → 媒体权限与垃圾词」中可多选删除或清空垃圾词。收件箱的「全部已读」会清除当前机器人、当前收件范围内所有待回复标记，包括筛选外的会话。话题群回复成功后，侧栏角标随收件箱同步更新，群内聊天记录继续保留。

在「AI 防广告与翻译」中，首条外链、垃圾词去混淆、新访客观察期和本地机器学习规则可单独保存，无需 API 密钥。AI 服务地址可点击 OpenAI、DeepSeek 或 OpenRouter 预设填入，也可以直接输入兼容服务的公网 HTTPS 根地址（如 `https://api.example.com/v1`）。系统自动追加 `/chat/completions`。更换服务后，填写对应的模型和新密钥，点击「测试连接」确认后保存。

### 账号和可选服务

默认仅凭邀请码注册。管理员可在「系统设置」更改注册策略和默认配额，在用户管理中维护账号、角色、机器人配额与密码。登录会话有效期为 12 小时。

可在 Cloudflare 控制台为 Worker 增加以下 Secrets，也可以逐项运行 `npx wrangler secret put 变量名`。登录和普通双向转发只需初始凭据。外部服务可按需启用。

| 变量 | 用途 |
| --- | --- |
| `MASTER_BOT_TOKEN` | 使用独立的母机器人，在「系统设置」点击「连接母机器人」注册 Webhook 和 Mini App 菜单。使用 Telegram 登录组件时，在 @BotFather 为母机器人设置本站域名。 |
| `TURNSTILE_SITE_KEY`、`TURNSTILE_SECRET_KEY` | 在 Turnstile 组件中允许本站域名，配置两项后再启用验证。 |
| `AI_BASE_URLS` | 可追加兼容 Chat Completions 和 JSON 输出的 HTTPS 服务根地址，多个地址用英文逗号分隔。内置 OpenAI、DeepSeek、OpenRouter。各机器人在「AI 防广告与翻译」中单独设置模型和密钥。 |
| `TG_API_URLS` | 允许的自定义 Telegram Bot API 根地址，多个 HTTPS 地址用英文逗号分隔。默认使用 Telegram 官方服务。仅添加可信服务，Bot Token 会发送给所选地址。 |

TGuard 的 HTTPS 根地址和 API 密钥在机器人验证设置里填写。启用 AI 后，相关正文和媒体说明会发往所选服务。D1 保存账号、访客、会话原文、译文、拦截内容及媒体引用，媒体文件保留在 Telegram。

### 运行与用量

广播可按全部未封禁访客或标签发送。每台机器人同时运行一个广播任务，首批立即处理，后续由每分钟的 Cron Trigger 续发，每批最多 20 人。暂停、切换群或更新连接会取消剩余广播。定时任务也会清理过期会话、验证缓存与去重记录。群内运行信息显示 Cloudflare 节点和站点地址，部分高级配置从群菜单跳转网页。

## 免费版用量

cf.3 默认启用以下优化。部署时沿用现有 Worker 和 D1 即可。

- 收件箱每次同步发送一个请求。没有变化时只检查版本，有变化时读取当前页。连续空闲时，检查间隔从 5 秒逐步延长到 10、20、30 秒。切换到后台时暂停，回到前台立即检查。需要马上读取消息时点击「立即同步」。
- 访客、待回复、普通消息、拦截、图片和链接列表按索引分页。网页回复和审核直接更新待回复数。消息趋势按 15 分钟分段汇总，再按机器人时区划分日期。统计结果在同一 Worker 实例内最多缓存 60 秒，数据变更会更新版本。
- 过期登录、验证记录、去重记录和过期统计每 15 分钟清理。广播队列仍每分钟检查一次。

### 本地用量对比

使用 Miniflare 的 D1 计数器对比 cf.2 和 cf.3。每 10 条历史消息对应一名访客，默认首页显示 40 个会话和 50 条消息。表中数据为每次同步的 D1 读取行数，包含登录校验和机器人归属查询。运行 `npm test` 可复测新版。

| 历史消息 | cf.2 每次刷新 | cf.3 首次或有变化 | cf.3 无变化 |
| ---: | ---: | ---: | ---: |
| 1,000 | 4,296 | 237 | 4 |
| 10,000 | 42,997 | 237 | 4 |
| 50,000 | 214,998 | 237 | 4 |

按 30 秒间隔计算，单个空闲前台页面每小时约 120 次请求、480 行读取。关键词搜索、翻页、消息处理、统计和广播另计。登录会话有效期为 12 小时。

免费计划每个账号每天可使用 [10 万次 Workers 请求](https://developers.cloudflare.com/workers/platform/pricing/) 和 [D1 500 万行读取、10 万行写入](https://developers.cloudflare.com/d1/platform/pricing/)，[每个数据库上限 500 MB](https://developers.cloudflare.com/d1/platform/limits/)。数据库索引和汇总表也会产生写入。上线后在 Cloudflare 控制台查看 D1 的 Rows read、Rows written、Storage 和 Workers 的 CPU time。密码计算、大批量广播和备份恢复仍可能触及免费计划的 [单次 CPU 时间限制](https://developers.cloudflare.com/workers/platform/limits/)。

### 可选的历史消息清理

**默认永久保留消息。** 需要控制数据库增长时，先导出 D1 备份，再运行 `npx wrangler secret put HISTORY_DAYS`，输入 30 至 3650 的整数，例如 `90`。设置对全站所有机器人及各收件范围生效。运行 `npx wrangler secret delete HISTORY_DAYS` 可停止后续清理。

启用后每 15 分钟检查最多 200 条记录，最多删除 20 条超过保留天数的消息。每个会话的最新消息、尚未回复的来信、拦截箱记录及其关联原文会保留。清理会删除对应的 D1 正文、译文和 Telegram 消息映射，旧消息将无法再通过原映射引用回复。Telegram 聊天记录、访客资料和本地分类样本保留。

## 升级

Cloudflare 版的后续修复随 `main` 发布。通过 Fork 部署时，先在 GitHub 点击 **Sync fork → Update branch**，再到 Workers 检查 `main` 的构建和部署结果。原先连接 `codex/cloudflare` 的站点，请将生产分支改为 `main`，根目录设为 `cloudflare`，沿用原 Worker、D1 和密钥。

在「系统设置 → 面板版本」点击「检查版本」，可查看当前部署与上游 GitHub `main` 的提交号。GitHub API 不可用时，系统会通过 GitHub 的公开提交订阅核对最新提交号。提交号不同时，系统会尝试比较变更文件。仅 README 或 `docs/` 下的 Markdown 文档有变化时，面板会提示无需升级。若无法获取变更详情，可点击「查看差异」。检查版本不会自动部署。

Workers Builds 和本地 Git 仓库构建会自动记录提交号。使用不含 Git 历史的源码包时，可在构建前将环境变量 `BETTERFORWARD_COMMIT` 设为源码对应的完整 40 位提交号。缺少提交号时，面板会提示当前构建未标注提交号。

**已有站点使用 `npm run deploy`，保留原密钥和数据库。** 将原 Worker 名称、数据库名称、`database_id` 和自定义域名配置填到新版 `wrangler.jsonc`，保留新版 `assets`、`triggers` 与绑定名 `DB`。在切换期间暂停写入，先[导出 D1](https://developers.cloudflare.com/d1/cli-commands/#d1-export)。

```sh
npm ci
npx wrangler login
npx wrangler d1 export DB --remote --output before-upgrade.sql
npm run check
npm run deploy
```

`deploy` 先构建，再应用远程迁移，最后发布新版 Worker。`0007_pending.sql` 会重新计算待回复数量，排除已封禁访客并保留会话记录。cf.2 升级时，`0006_usage.sql` 会重建消息索引、初始化待回复数和近期统计。迁移保留已有消息，建议在低峰期执行。cf.1 升级还会把机器人、私聊绑定和历史消息归入初始管理员，原会话失效。使用 `admin` 和原 `ADMIN_PASSWORD` 重新登录，在新域名或需要刷新 Telegram 命令菜单时重新启用机器人。保留升级前的数据库导出和旧版本，以便配套回退。

## 备份与恢复

在机器人详情下载单机器人备份，或在「系统设置」下载整站备份。使用 10 至 256 个字符的备份密码。文件扩展名为 `.bfb`，Cloudflare 版格式为 `BFC2`，采用 AES-256-GCM 加密。

- 单机器人恢复在「系统设置 → 恢复机器人备份」中选择归属用户，输入原机器人的有效 Token 和备份密码。已托管的机器人无法重复导入。
- 整站恢复需要没有其他用户、机器人和邀请码的空白新站。将新站的 `TOKEN_KEY` 设置为原站密钥，并同步本地密钥备份。登录初始管理员，打开「系统设置 → 恢复 Cloudflare 版整站备份」。恢复会替换初始账号、接管已启用的机器人。重新登录后检查连接与母机器人配置。
- 快照按转换后的 JSON 计算，上限 **14 MiB**。较大站点使用 D1 导出，另存原密钥。备份包含消息和媒体引用，临时登录会话、验证缓存及进行中的广播不随快照恢复。

## 迁移原版数据

### 单机器人和单机 SQLite

管理员可在「系统设置」上传 Docker 版单机器人 `BFB1` 备份，也可选择「导入单机数据」，提供一致的 `storage.db` 快照、原话题群 ID、Token 和可选的 `spam_keywords.json`。浏览器本地解密旧备份、读取 SQLite，再提交转换后的快照。迁移前停止旧服务写入，并保留原始文件。旧版未保存的聊天原文无法回填。

### Docker 整站备份

1. 在原站确认 ID 1 为启用中的管理员且有用户名。下载整站 `.bfb` 备份，保留原 `MASTER_ENCRYPTION_KEY`。在目标空白站的部署目录运行过 `npm ci` 后，确认 `.secrets.json` 里的 `TOKEN_KEY` 与目标 Worker 一致。
2. 在本机该目录新建 `.migration.json`，填入原备份密码和原主密钥。

```json
{"password":"原备份密码","master":"原 MASTER_ENCRYPTION_KEY 的值"}
```

3. 将旧备份放在该目录并命名为 `platform.bfb`，运行本地转换命令。

```sh
node scripts/migrate-site.js platform.bfb
```

4. 在空白新站的「系统设置」中恢复 `converted.bfb`，使用原备份密码。转换会用目标站密钥重新加密 Token 和 AI 密钥。Docker 版账号密码不会迁移。ID 1 使用原用户名和目标站的 `ADMIN_PASSWORD` 登录，其余用户由管理员重设密码，或使用已绑定的 Telegram 登录。
5. 核对用户、机器人、话题、历史消息和过滤规则，检查外部服务地址和密钥配置。迁移完成后将密钥与备份移至安全位置。

## 本地开发与测试

将 `.dev.vars.example` 复制为 `.dev.vars`，设置至少 16 个字符的独立测试密码及 32 字节随机密钥。下列命令生成 Base64 格式的 `TOKEN_KEY`。

```sh
node -e "console.log(require('node:crypto').randomBytes(32).toString('base64'))"
npm run dev
```

`npm run check` 在 Miniflare 中运行 Worker 与 D1 集成测试，构建 Vue 控制台并执行 Wrangler 部署预检。测试模拟 Telegram、AI、Turnstile 和 TGuard 的外部请求。真实机器人接入需要公网 HTTPS。仓库构建读取 `../web`，独立部署包使用包内的 `web` 目录。
