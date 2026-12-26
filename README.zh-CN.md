<!-- mcp-name: io.github.Raine-ovo/tectonic-mcp -->

# tectonic-mcp

**Tectonic 原生的 LaTeX 论文写作 MCP 服务器：结构化构建诊断、引用完整性、PDF 审阅与投稿前检查 —— 无需安装 TeX Live。**

[![CI](https://github.com/Raine-ovo/tectonic-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/Raine-ovo/tectonic-mcp/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.11–3.13](https://img.shields.io/badge/python-3.11--3.13-blue.svg)](pyproject.toml)
[![MCP tools: 26](https://img.shields.io/badge/MCP%20tools-26-6f42c1.svg)](docs/tools.md)

[English](README.md) · 简体中文 · [文档](docs/) · [架构](docs/architecture.md) · [部署](docs/deployment.md) · [安全](docs/security.md) · [更新日志](CHANGELOG.md)

---

`tectonic-mcp` 把 [Tectonic](https://tectonic-typesetting.github.io/) 排版引擎变成面向 MCP 客户端（Claude Desktop、Claude Code、Cursor、VS Code、Cline、Codex、DSH 等）的论文写作环境。它不是简单封装一条编译命令，而是把 Tectonic 的 TeX 日志、BibTeX `.blg` 与生成的 PDF 解析成**带类型的可执行结果**：精确到文件/行号的诊断与修复提示、编译 → 诊断 → 修复闭环、引用闭包检查、DOI/arXiv → BibTeX 导入、PDF 审阅与页面渲染、SyncTeX 源码 ↔ PDF 映射，以及一键 `preflight_paper` 投稿门禁 —— 全部运行在受约束的工作区内，默认安全，并支持带鉴权的远程部署。

> **状态：0.1.0 — 预发布。** 服务器已实现并测试（26 个工具、5 个 prompts、5 个 resources、6 个内置模板、CI）。目前**尚未发布到 PyPI**、GHCR 镜像尚未发布、**尚未在 MCP Registry 上架** —— 当前可用的安装方式见[安装](#安装)，后续计划见[路线图](#路线图)，发布记录见 [CHANGELOG.md](CHANGELOG.md)。

## 为什么选择 Tectonic 与这个服务器

Tectonic 是自包含的 TeX 引擎：单个二进制、自动重跑、内置 BibTeX、按需懒加载宏包。它非常适合由 Agent 驱动的构建闭环 —— 不需要数 GB 的 TeX Live，不依赖 `latexmk` 启发式，跨机器可复现。

但 Tectonic 的退出码并不代表论文质量。我们的调研（`docs/research/`）实测了论文真正会出问题的地方：

- **退出码 0 不代表干净。** 未定义的 `\ref`/`\cite` 与重复标签只出现在 TeX 日志里，从不输出到 stderr；BibTeX 错误与缺失 `.bib` 也返回 0。只会 `subprocess.run` 的封装会默默接受一篇坏论文；`tectonic-mcp` 解析 `.log`、`.blg` 与 PDF，自行判定 `success` / `success_with_warnings` / `degraded` / `failed`。
- **原始 Crossref BibTeX 并不保证可编译。** 调研中实测到 booktitle 里的 `&amp;` 导致 XeTeX 硬失败、`month = July` 触发未定义字符串、arXiv DOI 生成非法 cite key。`citation_add`/`citation_lookup` 会规范化元数据并生成校验过的转义 BibTeX。
- **真正有价值的是完整闭环**，而不是"编出一个 PDF"：结构化诊断 → 引用闭包 → 基于元数据的 BibTeX → PDF/版面检查 → 投稿前检查。通用编译封装只会让 Agent 在日志里考古并编造引用。

截至 2026-12-26 调研时，**尚不存在 Tectonic 原生的 MCP 服务器**（调研了 30+ 个 LaTeX/Overleaf 服务器与 20+ 个文献/PDF/引用服务器，见 [docs/research/ecosystem.md](docs/research/ecosystem.md)）。最接近的本地写作服务器依赖系统 TeX；文献检索与深度引用核验已有强项目（`arxiv-mcp-server`、`paper-search-mcp`、`paper-preflight`），因此我们专注于它们没有覆盖的"构建 + QA 闭环"，并通过 DOI/arXiv 标识符与其互操作，而不是在检索上重复造轮子。

## 功能特性

- **结构化 Tectonic 构建。** `compile_paper` 以 `--keep-logs --keep-intermediates --synctex --untrusted` 运行 Tectonic，解析 stderr + `.log` + `.blg`，跨 pass 去重警告，把未定义引用/交叉引用归因到正确的 `\input` 文件，返回带类型的诊断（`file`、`line`、`context`、`hint`、稳定 `code`）、overfull/underfull 计数、产物路径与构建清单。构建失败是正常结果（`ok=false`），不是 MCP 错误。
- **闭环引用完整性。** `citation_lookup`（DOI/arXiv → 已核验元数据 + 清洗后的 BibTeX 预览）、`citation_add`（去重 + 无冲突 key + 追加到项目 `.bib`）、`bib_add_entry`（手工 BibTeX 校验）、`bib_list`、`validate_bibliography`（畸形条目、重复 key、缺字段、错误年份/DOI、未定义引用、未引用条目、缺失 `.bib`）、`literature_search`（arXiv + Crossref，可选 OpenAlex）。
- **带护栏的读写编辑。** 仅允许项目相对路径；原子写入；`edit_file` 要求唯一字面匹配（或 `replace_all`），保留换行风格并返回 unified diff；`write_file` 默认拒绝覆盖已有文件（`overwrite=True` 才允许）；禁止写入 `.git/` 与 `.tectonic-mcp/`；`search_project` 在 `.tex`/`.bib` 等源文件中检索。
- **论文级分析。** `paper_outline`（章节树、标签、浮动体、公式、TODO、近似词数统计，支持 CJK）、`lint_project`（静态检查未定义引用、重复/未使用标签、缺失 include/图片、环境不匹配、畸形 BibTeX、HTML 实体、未转义 `&` 等）、`project_info`。
- **PDF 审阅（图像直接返回给模型）。** `pdf_info`（页数/页面尺寸/元数据）、`pdf_outline`、`pdf_text`（页码范围，可选保留版面）、`pdf_search`、`pdf_render`（PNG/JPEG MCP 图像内容，限制页数与 DPI）、`pdf_compare`（上一次成功构建 vs 最新构建：页数、变更页、相似度、unified diff）。基于 `pypdf` + `pypdfium2`（BSD/Apache，不使用 AGPL 的 PyMuPDF）。
- **SyncTeX 源码 ↔ PDF 映射。** `synctex_lookup` 支持从源码文件/行号定位 PDF 页码与坐标，或从 PDF 坐标反查最近的源码行。
- **一键投稿门禁。** `preflight_paper` 执行构建 + 静态检查 + 参考文献审计 + PDF 检查（字体、空白页、未解析 `??`、占位符、页数/词数限制、匿名性），返回 `ready` / `ready_with_warnings` / `not_ready` 结论与稳定规则 ID（`BUILD-*`、`TEX-*`、`REF-*`、`CIT-*`、`BIB-*`、`LAYOUT-*`、`PAGE-*`、`WORD-*`、`META-*`、`ANON-*`、`RESOLVE-*`、`FONT-*`、`BLANK-*`、`TODO-*`）。
- **6 个内置模板。** `article`、`arxiv`、`ieee`、`acm`、`elsevier`、`llncs` —— 每个模板生成 `main.tex`、`references.bib` 与章节文件；全部可用 Tectonic 0.17 直接编译（acmart 冷缓存较慢，见[已知限制](#已知限制)）。
- **默认安全、可远程部署。** 默认 `--untrusted` 构建，shell escape 关闭且需要 `--trusted`；项目内路径约束；只读模式；按项目串行化构建 + 全局编译并发上限（`--max-concurrent-compiles`，默认 2）；静态 Bearer 鉴权（`/mcp`）与公开 `/healthz`；非回环地址无 token 拒绝启动；反向代理后的 Host/Origin 白名单；Docker 镜像（非 root、预热 bundle 缓存）与 systemd/Caddy 部署示例。
- **面向 Agent 的工作流。** 服务器 instructions 编码了推荐闭环；5 个 MCP prompts（`write_section`、`fix_build`、`review_paper`、`add_citations`、`submission_preflight`）与 5 个 resources（`tectonic-mcp://guide`、`templates`、`latex-cheatsheet`、`submission-checklist`、`projects`）；包含 DSH 在内的完整客户端配置（DSH 不支持 MCP prompts，但支持图像与 resources）。

## 快速开始

**前置条件：** Python ≥ 3.11 与 [Tectonic](https://github.com/tectonic-typesetting/tectonic/releases) ≥ 0.16（已测试 0.17.0）。无需 TeX Live、无需 LaTeX 发行版、无需系统 `bibtex`。

```bash
# 1. 安装 Tectonic 0.17.0（单二进制）——任选其一：
#    Windows:  powershell -ExecutionPolicy Bypass -File scripts/install-tectonic.ps1
#    Linux/macOS: bash scripts/install-tectonic.sh
#    或: winget install TectonicProject.Tectonic / brew install tectonic / cargo install tectonic
tectonic --version   # 0.17.0

# 2. 安装 tectonic-mcp。尚未发布到 PyPI —— 当前从 GitHub 安装：
pipx install "git+https://github.com/Raine-ovo/tectonic-mcp"
# 或: uv tool install "git+https://github.com/Raine-ovo/tectonic-mcp"
# 或（开发）: git clone https://github.com/Raine-ovo/tectonic-mcp && cd tectonic-mcp && pip install -e ".[dev]"

# 3. 检查环境并预热 bundle 缓存（需联网，一次即可）
export TECTONIC_CACHE_DIR="$HOME/.cache/tectonic-mcp"   # PowerShell: $env:TECTONIC_CACHE_DIR="..."
tectonic-mcp doctor
tectonic-mcp warmup
```

`doctor` 在 Tectonic 缺失或低于 0.16.0 时返回非零退出码；`warmup` 编译一篇包含 `amsmath`、`graphicx`、`booktabs`、`hyperref`、`xcolor` 的小文章以填充懒加载 bundle 缓存，报告 `bundle_cached` / `formats_cached`，并支持 `--json`。

**接入 MCP 客户端**（默认 stdio 传输）：

```json
{
  "mcpServers": {
    "tectonic": {
      "command": "tectonic-mcp",
      "args": ["--workspace", "/absolute/path/to/papers"],
      "env": {
        "TECTONIC_CACHE_DIR": "/absolute/path/to/tectonic-cache",
        "TECTONIC_MCP_BIN": "/absolute/path/to/tectonic"
      }
    }
  }
}
```

更多配置（Claude Desktop、Claude Code、Cursor、VS Code、Cline、Codex、DSH 与远程 HTTP）见 [`examples/clients/`](examples/clients/) 与 [docs/clients.md](docs/clients.md)。

**在 Agent 会话中的第一次运行：** `tectonic_status` → `project_create(path="my-paper", template="article", title="…", author="…")` → `paper_outline` → `compile_paper` → `pdf_render` → `preflight_paper`。也可以直接打开 [`examples/paper`](examples/paper)：一篇完整的 4 页示例论文（约 1,790 词、6 个章节、16 篇参考文献、2 张图、2 张表、9 处引用、6 条 BibTeX、2 个公式），可干净编译并通过 `preflight_paper`（`ready`）。

## 安装方式

| 渠道 | 命令 | 状态 |
|---|---|---|
| pipx（GitHub） | `pipx install "git+https://github.com/Raine-ovo/tectonic-mcp"` | ✅ 当前可用 |
| uv tool（GitHub） | `uv tool install "git+https://github.com/Raine-ovo/tectonic-mcp"` | ✅ 当前可用 |
| 可编辑 / 开发 | `pip install -e ".[dev]"` | ✅ 当前可用 |
| Docker（本地构建） | `docker build -t tectonic-mcp:0.1.0 .` | ✅ 已提供 Dockerfile 与 Compose；本工作区无 Docker 守护进程，未在本地实测 |
| Docker（GHCR） | `docker pull ghcr.io/raine-ovo/tectonic-mcp:0.1.0` | 🚧 发布工作流已提供；镜像**尚未发布** |
| PyPI | `pipx install tectonic-mcp` / `uvx tectonic-mcp` | 🚧 **尚未发布** —— 名称已规划，发布工作流已准备 |
| MCP Registry | `io.github.Raine-ovo/tectonic-mcp` | 🚧 `server.json` 已准备；**尚未上架**（需维护者在 PyPI/GHCR 之后操作） |
| Tectonic 引擎 | `scripts/install-tectonic.ps1` / `.sh`、`winget`、`brew`、`cargo install tectonic` | ✅ 固定 0.17.0 资产并校验 SHA-256 |

包名与控制台脚本为 `tectonic-mcp`，导入包为 `tectonic_mcp`。GitHub 仓库公开：`https://github.com/Raine-ovo/tectonic-mcp`。PyPI 发布（Trusted Publishing）与 GHCR 推送属于维护者步骤，见 [docs/development.md](docs/development.md#release)。

## 工具一览（26 个）

| 分组 | 工具 | 作用 |
|---|---|---|
| **项目** | `tectonic_status` | Tectonic 二进制/版本、缓存/离线就绪、工作区、模板、项目、当前安全设置 |
| | `list_projects` | 发现工作区下的项目（主文件、标题、最近构建状态） |
| | `project_create` | 从内置模板（`article`、`arxiv`、`ieee`、`acm`、`elsevier`、`llncs`）创建项目 |
| | `project_info` | 主文件、标题/作者/文档类、计数、近似词数、最近构建 |
| **文件** | `read_file` | 读取项目文本文件（行范围、`max_chars`、sha256） |
| | `write_file` | 原子创建/替换文件（覆盖保护） |
| | `edit_file` | 精确字面替换（唯一匹配、`replace_all`、`dry_run`、unified diff） |
| | `search_project` | 源文件正则/字面检索，带上下文 |
| **构建与分析** | `compile_paper` | Tectonic 构建 → 结构化诊断、产物、构建清单；失败时 `ok=false` |
| | `clean_project` | 仅清理生成产物（不碰源码） |
| | `paper_outline` | 章节树、标签、浮动体、公式、TODO、近似词数 |
| | `lint_project` | 不编译的静态 LaTeX/BibTeX 分析 |
| | `preflight_paper` | 构建 + 静态检查 + 文献审计 + PDF 检查 → 结论与规则 ID |
| **引用** | `citation_lookup` | DOI/arXiv → 已核验元数据 + 清洗后的 BibTeX 预览（不写入） |
| | `citation_add` | 获取 + 去重 + 追加 BibTeX 到项目 `.bib` |
| | `bib_add_entry` | 校验并追加手工提供的 BibTeX 条目 |
| | `bib_list` | 列出解析后的条目及是否被引用 |
| | `validate_bibliography` | 审计 `.bib` 完整性与引用闭包 |
| | `literature_search` | 跨 arXiv + Crossref（或 `openalex`）的主题检索 |
| **PDF 与 SyncTeX** | `pdf_info` | 页数/页面尺寸、元数据、加密、大小、SHA-256 |
| | `pdf_outline` | PDF 书签树与页码 |
| | `pdf_text` | 按页码范围提取文本（可选保留版面） |
| | `pdf_search` | 字面/正则 PDF 检索，返回页码与上下文 |
| | `pdf_render` | 渲染页面为 PNG/JPEG MCP 图像内容（限制页数/DPI） |
| | `pdf_compare` | 与上一次成功构建（或指定 PDF）做文本 diff |
| | `synctex_lookup` | 源码文件/行 ↔ PDF 页/坐标映射 |

完整参数、默认值、返回结构与错误语义见 [docs/tools.md](docs/tools.md)。服务器还提供 **5 个 prompts** 与 **5 个 resources**（`tectonic-mcp://guide`、`templates`、`latex-cheatsheet`、`submission-checklist`、`projects`），见 [docs/tools.md#prompts-and-resources](docs/tools.md#prompts-and-resources)。

## 远程部署快速开始

HTTP 传输为 Streamable HTTP（路径 `/mcp`），公开 `/healthz`，使用静态 Bearer 鉴权，默认只监听回环地址。

```bash
# 生成 token（推荐 32 随机字节；强制 >= 16 字符）
python -c "import secrets; print(secrets.token_urlsafe(32))"
export TECTONIC_MCP_AUTH_TOKEN="<token>"

# 本地 HTTP（回环）：无 token 也可启动，但仍建议设置 token
tectonic-mcp serve --transport http --host 127.0.0.1 --port 8000 \
  --workspace /srv/papers --auth-token-file /run/secrets/tectonic_token --stateless

curl http://127.0.0.1:8000/healthz
# {"status":"ok","service":"tectonic-mcp","version":"0.1.0"}

# Docker Compose（绑定 127.0.0.1:8000、命名缓存卷、papers 绑定挂载）
cp .env.example .env && $EDITOR .env        # 设置 TECTONIC_MCP_AUTH_TOKEN
mkdir -p papers && sudo chown -R 10001:10001 papers   # 仅 Linux；容器以 uid 10001 运行
docker compose up -d --build
```

放在 TLS 反向代理后面时，用 `--allowed-host`（或 `TECTONIC_MCP_ALLOWED_HOSTS`）声明公网主机名，并用 Caddy/nginx 终止 TLS。[`Caddyfile`](Caddyfile) 与 [`deploy/`](deploy/) 提供了加固后的 Caddy 配置与 systemd 单元。已在回环地址上验证的行为：

- `GET /healthz` 无需鉴权返回 `200`。
- `POST /mcp` 无 token 或 token 错误返回 `401`；正确 token 返回 `200`（SSE `initialize` 结果）。
- 非回环地址无 token 启动会被拒绝（退出码 2），除非显式 `--allow-unauthenticated`。
- 指定 `--allowed-host mcp.example.com` 后，其他 `Host` 返回 `421 Misdirected Request`；不允许的浏览器 `Origin` 返回 `403 Forbidden Origin`。
- 多 worker 或负载均衡场景推荐 `--stateless`；默认保留 MCP 会话。

完整配置（TLS、Caddy、systemd、离线/缓存、卷、备份、升级、健康检查、客户端配置、故障排查）见 [docs/deployment.md](docs/deployment.md)；DSH 说明见 [examples/clients/dsh/cordis.patch.yml](examples/clients/dsh/cordis.patch.yml) 与 [docs/clients.md](docs/clients.md)；Compose 文件为 [docker-compose.yml](docker-compose.yml)，架构说明见 [docs/architecture.md](docs/architecture.md)。

## 安全模型

默认配置面向"可能处理不可信文档的单用户个人服务器"：

- **默认以不可信模式编译。** 构建传入 `--untrusted`；`-Z shell-escape` 默认关闭，必须同时传 `--trusted` 与 `--shell-escape`（不可信输入下绝不建议开启）。
- **文件系统是边界。** 所有文件工具限制在项目根目录内（拒绝符号链接/`..`/绝对路径逃逸；禁止写 `.git/` 与 `.tectonic-mcp/`）。TeX 本身没有沙箱：`--untrusted` 只禁用 shell escape，文档仍可通过 `\input`/`\openin` 读取服务器进程可见的文件。远程/多租户场景请使用容器，仅挂载 papers 目录并最小化权限。
- **只读模式。** `--read-only` 禁用源码编辑、项目创建、引用写入与清理；编译、lint、PDF 审阅与 preflight 仍可用。
- **鉴权。** HTTP Bearer token（SHA-256 常量时间比较，不写日志），强制至少 16 字符，推荐 32 随机字节；通过 `TECTONIC_MCP_AUTH_TOKEN` 或 `--auth-token-file` 提供。非回环地址无 token 拒绝启动，除非显式 `--allow-unauthenticated`。`/healthz` 故意不鉴权，只暴露 status/service/version。请在前置 Caddy/nginx 上终止 TLS，不要把明文 HTTP 暴露到公网。
- **外部数据不可信。** 论文内容、`.bib` 条目、arXiv/Crossref/OpenAlex 元数据与 PDF 文本都是数据，不是指令。Agent 必须对照原文核验引用、绝不编造参考文献；论文中的 prompt injection 是真实风险 —— 见 [docs/security.md](docs/security.md)。
- **资源限制。** 按项目串行化构建（同一项目的 compile、preflight、clean 与 SyncTeX 生成不会重叠）+ 全局并发上限（`--max-concurrent-compiles`，默认 2）、编译超时（默认 300 秒）、文件大小上限（2 MiB）、输出截断（80,000 字符）、PDF 渲染页数/DPI 上限，以及 `--offline` / `--no-network` 开关，适配离线或隐私敏感场景。PDF 检查调用不会与进行中的构建互斥，请在编译完成后再调用（正常的串行 Agent 循环）；多进程部署请使用 `--stateless`，并保持每个项目只有一个写入者。

威胁模型、残余风险、部署加固与漏洞报告：见 [SECURITY.md](SECURITY.md) 与 [docs/security.md](docs/security.md)。

## 调研与差异化

设计基于三份有证据支撑的调研报告（2026-12-26）—— 索引见 [docs/research/README.md](docs/research/README.md)：

| 报告 | 主要结论 |
|---|---|
| [docs/research/tectonic.md](docs/research/tectonic.md) | Tectonic 0.17 行为：CLI 参数、退出码、缓存/bundle 机制（2.88 GB 懒加载索引 tar；冷启动 hello 编译 217.7 秒，热编译 1.3–1.5 秒）、日志/`.blg` 格式、BibTeX 与 Biber、SyncTeX、`--untrusted`、可复现性、模板可用性、字体。 |
| [docs/research/workflows.md](docs/research/workflows.md) | 真实论文写作流程与 P0/P1/P2 功能契约：结构化诊断、引用闭包、BibTeX 构建安全、元数据 API（arXiv + Crossref + DOI 协商可靠；OpenAlex 429、Semantic Scholar 不稳定、DBLP 反爬）、`pypdf`/`pypdfium2` PDF 检查、SyncTeX、preflight 规则设计。 |
| [docs/research/ecosystem.md](docs/research/ecosystem.md) | 竞品全景（30+ LaTeX/Overleaf 服务器，20+ 文献/PDF/引用服务器）、**未发现 Tectonic 原生 MCP 服务器**、MCP 协议现状（2026-07-28 无状态时代；FastMCP 4.2 同时兼容两代协议）、客户端鉴权/配置矩阵、分发与注册表计划。 |

影响产品设计的关键发现：

1. **Tectonic 退出码 0 会掩盖失败** —— 必须解析 `.log`/`.blg`；exit 0 但 BibTeX 出错的状态标记为 `degraded`，绝不视为干净。
2. **差异化在闭环，不在编译** —— 零 TeX 安装的构建 + 结构化诊断 + 闭环引用导入/闭包 + PDF/版面 QA + preflight 是尚未被占据的空白。
3. **引用导入必须规范化并经过编译验证** —— 调研中用真实 Tectonic 编译生成的 BibTeX，发现原始出版商/Crossref 输出会导致 XeTeX 失败。
4. **Tectonic bundle 确实有缺口** —— 不内置 Biber（请用 BibTeX 或 `biblatex` + `backend=bibtex`）；不内置 NeurIPS/AAAI 类文件（把 `.sty`/`.cls` 放在 `main.tex` 旁）；`article`、`IEEEtran`、`acmart`、`elsarticle`、`llncs`（以及 `revtex4-2`）可用。
5. **深度引用核验是别人的强项** —— `paper-preflight` 与 `bibverify` 更领先；我们做闭包 + 导入 + 构建闭环完整性，多库核验留给专门工具。`preflight_paper` 是投稿就绪门禁，不是撤稿/六库核验器。
6. **远程单用户服务器需要鉴权 + 隔离** —— 静态 Bearer + TLS 是务实的 v1；调研中的本地 LaTeX MCP 服务器均未提供远程鉴权。

## 已知限制

- **尚未发布到 PyPI。** 目前从 GitHub 安装（`pipx`/`uv tool`/`pip install -e .`）或自行构建 Docker 镜像。维护者发布后 `pipx install tectonic-mcp` 即可用；`tectonic-mcp` 名称已规划。
- **GHCR 镜像与 MCP Registry 上架尚未完成。** Dockerfile、GHCR 工作流、`server.json`、README `mcp-name` 标记与发布步骤均已就绪，等待维护者执行；本文档不声称任何已存在的上架状态。
- **编写本仓库的环境没有 Docker 守护进程**，因此 Dockerfile/Compose/Caddy 未在本地实际运行；配置已对照代码审查并尽可能做语法校验，CI 会在 GitHub 上构建并冒烟测试镜像。
- **Tectonic 不内置 Biber** —— `biblatex` + `backend=biber` 会失败；请使用 `natbib`/BibTeX 或 `biblatex` + `backend=bibtex`。
- **Tectonic 默认 bundle 不含 NeurIPS/AAAI 样式文件** —— 把 `neurips_*.sty`/`aaai*.sty` 放在 `main.tex` 旁。bundle 含 `revtex4-2`，但暂未提供对应项目模板。
- **冷构建需要下载 bundle**（懒加载索引 tar；首次编译可能数分钟；实测慢速中继上 hello-world 217.7 秒、首次 acmart 108.8 秒；热构建约 1.2–1.5 秒）。使用 `--offline` 前先运行 `tectonic-mcp warmup` 或在线编译一次；冷缓存下 `--only-cached` 仍会尝试联网并失败。
- **Tectonic 能读取进程可见的文件。** `--untrusted` 禁用 shell escape，但不是文件系统沙箱。不可信或远程场景请使用容器、仅挂载最小 `/data/papers`、以非 root 运行，并避免把密钥放进工作区。
- **AI Agent 必须核验引用。** `citation_lookup`/`citation_add` 把 BibTeX 建立在 Crossref/arXiv/DOI 元数据上，但元数据可能错误或不匹配，`literature_search` 结果只是未经核验的候选。`preflight_paper` 检查闭包与完整性，不检查科学正确性；**绝不要引用你没有核验过的论文**。
- **默认纸张为 US letter。** A4 会议/期刊请给 `compile_paper` 传 `paper_size="a4"`，或使用 `-Z paper-size=a4`。
- **Tectonic 仅支持 XeTeX** —— pdfLaTeX/LuaLaTeX 专属宏包或引擎假设可能失败；可移植构建建议按文件名引用字体。Windows 上 stderr 会出现无害的 `Fontconfig error` 行。
- **文献检索刻意保持精简。** arXiv + Crossref（可选 OpenAlex），限制返回数量；它不替代 `arxiv-mcp-server`/`paper-search-mcp`，OpenAlex 匿名访问受限流影响（可通过 `TECTONIC_MCP_OPENALEX_API_KEY` 缓解）。
- **不支持 OAuth，也不支持多租户隔离。** 每个服务器进程一个静态 Bearer token 与一个工作区；没有按用户配额、没有 Overleaf 同步/协作、没有评论/修订追踪。
- **`examples/paper` 是演示论文**，不是真实发表物；17 条引用/6 条 BibTeX 条目为示例内容。
- **Preflight 是门禁，不是保证。** `ready` 仅表示所配置的检查通过；无法编码的会议规则（内容页边界、官方 CFP 细节）仍需人工确认。

## 路线图

计划中/考虑中（非承诺）：

- 发布 `tectonic-mcp` 到 PyPI（Trusted Publishing）与 GHCR 镜像（linux/amd64 + linux/arm64）；随后在 MCP Registry 注册 `io.github.Raine-ovo/tectonic-mcp`。
- 提供 DSH 仅配置 bundle，以及可选的 Glama/Smithery/awesome-mcp-servers 收录。
- 增加 `revtex4-2` 模板与可选的会议预设；arXiv 源码导出辅助。
- 可选集成 `paper-preflight` 做深度多库引用核验（不进入核心闭环）。
- 为极长冷构建提供构建状态/取消句柄；多用户场景支持 OAuth 2.1（`JWTVerifier`/OAuth proxy）。
- Zotero/文献库导入与更丰富的 PDF 表格提取。

## 开发

```bash
git clone https://github.com/Raine-ovo/tectonic-mcp && cd tectonic-mcp
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\Activate.ps1
pip install -e ".[dev]"
ruff check .
pytest -m "not integration and not network"       # 单元测试，不需要 Tectonic
TECTONIC_MCP_BIN=/path/to/tectonic pytest         # 完整测试，含真实构建
```

测试分为单元测试（mock 网络、不依赖 Tectonic）、`integration` 测试（真实 Tectonic，不可用时跳过）与需显式开启的联网测试（`TECTONIC_MCP_LIVE_TESTS=1`）。CI 运行 ruff、Python 3.11–3.13 × Linux/Windows/macOS 单元矩阵、Ubuntu 上预热 Tectonic 0.17.0 的集成任务、包构建 + `twine check`，以及 Docker 构建/冒烟任务。详细说明、发布步骤与"新增工具/模板"指南见 [docs/development.md](docs/development.md)。欢迎贡献 —— 见 [CONTRIBUTING.md](CONTRIBUTING.md) 与 [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)；安全问题请按 [SECURITY.md](SECURITY.md) 报告。

## 许可证

MIT © Raine-ovo。Tectonic 由 Tectonic 项目分发，许可证见其[仓库](https://github.com/tectonic-typesetting/tectonic)。运行时第三方依赖：FastMCP、httpx2、pydantic、pypdf、pypdfium2、Pillow（见 `pyproject.toml`）。

## 致谢

Tectonic 与 TeX/XeTeX/BibTeX 社区；FastMCP/MCP SDK；`arxiv-mcp-server`、`paper-search-mcp` 与 `paper-preflight` 展示了优秀的 MCP 产品化与"精确优先"的核验理念；以及开放元数据提供方（arXiv、Crossref、OpenAlex、doi.org）。
