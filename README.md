# Firecrawl TGCNG 爬虫

使用 [Firecrawl](https://firecrawl.dev) API 爬取 [tgcng.com](https://www.tgcng.com/) 的 Telegram 群组/频道信息，并存储到本地 MySQL 数据库。

支持**断点续爬**：程序中断或重启后，自动从上次未完成的位置继续，不会重复抓取已完成的 URL。

## 功能特性

- 通过 Firecrawl 抓取网页，自动解析 Markdown 内容
- 提取群组名称、`https://t.me/xxx` 频道链接、`@username` 等核心字段
- 数据持久化到 MySQL，支持查询和二次处理
- **断点续爬**：每条 URL 记录 `pending` / `done` / `failed` 状态
- 失败自动重试（默认最多 3 次）
- 实时进度显示（已完成 / 待处理 / 失败）

## 环境要求

- Python 3.10+
- MySQL 5.7+ / 8.0+
- Firecrawl API Key（[获取地址](https://www.firecrawl.dev/)）

## 安装

```bash
# 克隆或进入项目目录
cd firecrawl-tgcng

# 创建虚拟环境
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

# 安装依赖
pip install -r requirements.txt

# 配置环境变量
cp .env.example .env
# 编辑 .env，填入 API Key 和 MySQL 连接信息

# 初始化数据库表
python main.py init-db
```

## 配置说明

在项目根目录创建 `.env` 文件（参考 `.env.example`）：

| 变量 | 说明 | 默认值 |
|------|------|--------|
| `FIRECRAWL_API_KEY` | Firecrawl API 密钥 | （必填） |
| `MYSQL_HOST` | MySQL 主机 | `127.0.0.1` |
| `MYSQL_PORT` | MySQL 端口 | `3306` |
| `MYSQL_USER` | MySQL 用户名 | `root` |
| `MYSQL_PASSWORD` | MySQL 密码 | （必填） |
| `MYSQL_DATABASE` | 数据库名 | `tgcng` |
| `TARGET_URL` | 爬取目标站点 | `https://www.tgcng.com/` |
| `MAP_LIMIT` | map 发现 URL 上限 | `5000` |
| `CRAWL_LIMIT` | Firecrawl 全站 crawl 上限 | `1000` |
| `BATCH_SIZE` | 每批抓取数量 | `50` |
| `MAX_RETRIES` | 失败 URL 最大重试次数 | `3` |

## 快速开始

**推荐用法**——一条命令启动断点续爬：

```bash
python main.py run
```

首次运行会自动 map 发现 URL，然后逐批抓取群组详情页。中断后再次执行同一命令即可继续。

```bash
# 查看当前进度
python main.py stats
```

## 命令详解

### `run` — 断点续爬（推荐）

自动从数据库恢复进度，循环抓取直到全部完成。

```bash
python main.py run [选项]
```

| 选项 | 说明 |
|------|------|
| `--remap` | 强制重新 map 发现 URL（默认跳过已有 URL 列表） |
| `--map-limit N` | map 阶段的 URL 上限，默认读取 `MAP_LIMIT` |
| `--batch-size N` | 每批抓取数量，默认读取 `BATCH_SIZE`（50） |
| `--total-limit N` | 本次运行最多处理 N 条，达到后暂停（下次 `run` 继续） |
| `--delay SEC` | 每条请求间隔秒数，默认 `0.5` |
| `--pause-between SEC` | 批次之间的暂停秒数，默认 `1.0` |

**示例：**

```bash
# 一直跑到全部完成
python main.py run

# 本次只跑 200 条，适合控制 API 用量
python main.py run --total-limit 200

# 加大批次、缩短间隔
python main.py run --batch-size 100 --delay 0.3

# 强制重新发现 URL 后再爬
python main.py run --remap --map-limit 10000
```

**典型使用场景：**

```bash
# 第一天：先跑 500 条
python main.py run --total-limit 500

# 第二天：直接继续，无需任何额外参数
python main.py run --total-limit 500

# 直到 stats 显示待处理为 0
python main.py stats
```

---

### `map` — 发现站点 URL

调用 Firecrawl Map API，将站点上的 URL 写入 `site_links` 表，作为后续抓取的队列。

```bash
python main.py map [选项]
```

| 选项 | 说明 |
|------|------|
| `--limit N` | 最大 URL 数量，默认 `MAP_LIMIT` |
| `--force` | 忽略已有记录，强制重新 map |

> 如果数据库中已有 URL 记录，默认会跳过 map。`run` 命令首次运行时会自动执行 map。

---

### `enrich` — 抓取一批群组详情

从待处理队列中取一批 URL，抓取详情页并解析 TG 链接。自动跳过已完成的 URL。

```bash
python main.py enrich [选项]
```

| 选项 | 说明 |
|------|------|
| `--limit N` | 本批处理数量，默认 `BATCH_SIZE` |
| `--all` | 忽略状态，按顺序从 `site_links` 取 URL |
| `--delay SEC` | 请求间隔，默认 `0.5` |

```bash
# 手动跑一批
python main.py enrich --limit 100

# 反复执行直到没有待处理项
python main.py enrich
python main.py stats
```

---

### `crawl` — Firecrawl 全站爬取

使用 Firecrawl Crawl API 批量爬取站点页面（消耗较多 API 额度）。适合需要原始页面内容的场景。

```bash
python main.py crawl [选项]
```

| 选项 | 说明 |
|------|------|
| `--limit N` | 最大页面数，默认 `CRAWL_LIMIT` |
| `--interval SEC` | 轮询 crawl 任务状态的间隔，默认 `5` |
| `--enrich` | crawl 完成后自动进入断点续爬补全群组详情 |
| `--enrich-limit N` | 补全每批数量，默认 `200` |
| `--delay SEC` | 补全请求间隔 |

```bash
python main.py crawl --limit 100 --enrich
```

---

### `scrape` — 抓取单个 URL

测试或补抓指定页面。

```bash
python main.py scrape --url "https://www.tgcng.com/page/jingjiou1.html"
```

---

### `reparse` — 重新解析已入库页面

用最新解析器重新处理 `pages` 表中的数据，**不消耗 Firecrawl API 额度**。

```bash
python main.py reparse
```

适用于升级了解析逻辑后，对历史数据重新提取 `join_link` 等字段。

---

### `stats` — 查看进度统计

```bash
python main.py stats
```

输出示例：

```
  pages: 15
  site_links: 5000
  tg_groups: 3200
  crawl_jobs: 1
  tg_groups_with_link: 2800
进度: 已完成 2800/5000 | 待处理 2100 | 失败 100
  上次处理: https://www.tgcng.com/info/855.html
```

---

### `init-db` — 初始化数据库

创建数据库和全部表结构（可重复执行，自动迁移新字段）。

```bash
python main.py init-db
```

## 工作流程

```
┌─────────────┐     ┌──────────────┐     ┌─────────────────┐     ┌───────────┐
│  map        │ ──▶ │ site_links   │ ──▶ │ enrich / run    │ ──▶ │ tg_groups │
│ 发现 URL    │     │ (待处理队列)  │     │ 抓取详情页       │     │ 群组数据   │
└─────────────┘     └──────────────┘     └─────────────────┘     └───────────┘
                                                │
                                                ▼
                                          ┌───────────┐
                                          │ pages     │
                                          │ 原始页面   │
                                          └───────────┘
```

1. **map**：发现站点上所有 `/info/` 和 `/page/` 详情页 URL
2. **enrich / run**：逐条抓取详情页，解析群组信息
3. 每完成一条立即标记 `done`，写入 `tg_groups` 和 `pages`
4. 中断后重启 `run`，自动跳过 `done` 状态的 URL

## 数据库表结构

程序使用 MySQL 数据库（默认库名 `tgcng`），包含以下表：

### `tg_groups` — 群组/频道信息（核心表）

| 字段 | 说明 |
|------|------|
| `page_url` | tgcng.com 详情页地址（唯一） |
| `group_name` | 群组/频道名称 |
| `telegram_username` | Telegram 用户名，如 `jingjiou1` |
| `join_link` | 频道链接，如 `https://t.me/jingjiou1` |
| `user_count` | 用户数，如 `4956.2k` |
| `update_date` | 页面显示的更新日期 |
| `summary` | 群组描述 |
| `logo_url` | 头像/logo 地址 |
| `page_type` | 页面类型：`info` / `page` / `tag` / `other` |

### `site_links` — URL 队列（断点续爬）

| 字段 | 说明 |
|------|------|
| `url` | 页面 URL（唯一） |
| `scrape_status` | `pending` / `done` / `failed` |
| `retry_count` | 失败重试次数 |
| `error_message` | 最近一次失败原因 |
| `scraped_at` | 完成抓取时间 |

### `pages` — 原始页面数据

存储 Firecrawl 返回的 markdown、metadata、links 等原始内容。

### `crawl_state` — 全局爬取状态

记录当前阶段、上次处理的 URL、进度统计。

### `crawl_jobs` — Firecrawl 任务记录

记录 map / crawl 任务的 job_id 和状态。

## 常用 SQL 查询

```sql
-- 查看已抓取且有频道链接的群组
SELECT group_name, telegram_username, join_link, user_count
FROM tg_groups
WHERE join_link IS NOT NULL AND join_link != ''
ORDER BY id DESC
LIMIT 20;

-- 查看待处理 URL 数量
SELECT scrape_status, COUNT(*) AS cnt
FROM site_links
WHERE url REGEXP '/(info|page)/[^/]+\\.html$'
GROUP BY scrape_status;

-- 查看失败记录
SELECT url, retry_count, error_message
FROM site_links
WHERE scrape_status = 'failed';

-- 导出 CSV（在 mysql 客户端中）
SELECT group_name, telegram_username, join_link, user_count, page_url
FROM tg_groups
WHERE join_link IS NOT NULL
INTO OUTFILE '/tmp/tg_groups.csv'
FIELDS TERMINATED BY ',' ENCLOSED BY '"'
LINES TERMINATED BY '\n';
```

## 断点续爬机制

| 状态 | 含义 | 重启后行为 |
|------|------|-----------|
| `pending` | 尚未抓取 | 会被 `run` / `enrich` 处理 |
| `done` | 已成功抓取并解析到链接 | **自动跳过** |
| `failed` | 抓取失败 | 自动重试（未超过 `MAX_RETRIES` 时） |

- 进度保存在 MySQL 中，不依赖本地文件
- `run` 命令检测到已有 URL 列表时，跳过 map 直接续爬
- 每条 URL 处理完立即提交状态，即使进程被 kill 也不会丢失已完成记录

## 项目结构

```
firecrawl-tgcng/
├── main.py              # 入口，CLI 命令
├── config.py            # 环境变量配置
├── database.py          # MySQL 操作、断点续爬状态
├── firecrawl_client.py  # Firecrawl API 封装
├── parser.py            # 页面内容解析（提取 t.me 链接等）
├── requirements.txt     # Python 依赖
├── .env.example         # 环境变量模板
└── README.md
```

## 注意事项

1. **API 额度**：tgcng.com 收录数百万群组，全量抓取消耗大量 Firecrawl 额度。建议用 `--total-limit` 分批执行。
2. **请求频率**：通过 `--delay` 控制间隔，避免触发 API 限流。遇到 `502` 等错误会自动标记 `failed` 并在下次重试。
3. **数据完整性**：频道链接（`join_link`）只在详情页中，列表页无法获取。必须通过 `enrich` / `run` 抓取详情页。
4. **邀请链接**：部分群组使用 `https://t.me/+xxxxx` 邀请链接格式，`telegram_username` 可能为 `+xxxxx` 形式的 hash。

## 故障排查

| 问题 | 解决方法 |
|------|---------|
| `请设置 FIRECRAWL_API_KEY` | 检查 `.env` 文件中 API Key 是否正确 |
| MySQL 连接失败 | 确认 MySQL 已启动，`.env` 中主机/端口/密码正确 |
| 大量 `failed` 记录 | 检查网络；增大 `--delay`；稍后重新 `run` 自动重试 |
| `join_link` 为空 | 执行 `python main.py reparse` 用新解析器重试；或对该 URL 执行 `scrape` |
| 进度不更新 | 执行 `python main.py init-db` 确保表结构最新 |

## 获取 Firecrawl API Key

1. 访问 [firecrawl.dev](https://www.firecrawl.dev/) 注册账号
2. 在 Dashboard 中创建 API Key
3. 写入 `.env` 的 `FIRECRAWL_API_KEY` 字段

或使用 CLI 安装：

```bash
npx -y firecrawl-cli@latest init --all -k YOUR_API_KEY
```
