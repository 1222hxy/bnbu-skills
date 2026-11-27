<div align="center">

<img src="assets/banner.jpg" alt="BNBU Skills Banner" width="100%" />

<br />

# BNBU Skills

**面向北师港浸大（BNBU）同学的 AI Agent Skills 技能合集**

兼容 **Antigravity** · **Codex** · **Claude Code** 等标准 `SKILL.md` 客户端，也可作为独立 Python CLI 直接运行

<p>
  <a href="https://github.com/1222hxy/bnbu-skills/actions/workflows/test.yml">
    <img src="https://github.com/1222hxy/bnbu-skills/actions/workflows/test.yml/badge.svg" alt="CI Tests" />
  </a>
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/Dependencies-Zero%20(Stdlib)-10B981" alt="Zero Dependencies" />
  <img src="https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-6366F1" alt="Cross-Platform" />
  <img src="https://img.shields.io/badge/Safety-Read--Only%20Allowlist-0EA5E9" alt="Read-Only Safe" />
  <a href="LICENSE">
    <img src="https://img.shields.io/badge/License-MIT-F59E0B" alt="MIT License" />
  </a>
</p>

[核心特性](#-核心特性) · [效果预览](#-效果预览) · [快速开始](#-快速开始) · [使用示例](#-使用示例) · [只读安全架构](#-只读安全架构) · [技能列表](#-技能列表)

</div>

---

## ✨ 核心特性

<table>
  <tr>
    <td width="50%" valign="top">
      <h3>🔒 严格只读白名单</h3>
      <p>内置 12 个只读 Moodle Web Service 白名单函数，绝不执行开始/提交测验、提交作业、发帖等任何写操作；拦截跨源重定向并自动剥离 URL 中的敏感参数。</p>
    </td>
    <td width="50%" valign="top">
      <h3>🧩 跨平台零依赖</h3>
      <p>100% 纯 Python 3.11+ 标准库实现，无需 <code>pip install</code>，Windows / macOS / Linux 开箱即用；本地 <code>config.json</code> 即可完成认证。</p>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <h3>📊 全量结构化拉取</h3>
      <p>并发汇总已选课程、测验时间与个人作答状态、作业 DDL、全部分页公告、章节大纲、日历与隐藏测验链接，不做脆性关键词过滤，交给 AI 准确整理。</p>
    </td>
    <td width="50%" valign="top">
      <h3>🛡️ 保护批注的增量下载</h3>
      <p>通过 <code>download-manifest.json</code> 哈希比对，保留本地已批注课件（冲突时另存 <code>.remote-*</code>）；校验文件大小、PDF 文件头、Office ZIP 完整性并防长路径截断。</p>
    </td>
  </tr>
</table>

---

## 👀 效果预览

<p align="center">
  <img src="assets/demo-preview.svg" alt="BNBU iSpace Skill Chat and CLI Preview" width="100%" />
</p>

---

## 🚀 快速开始

### 1. 安装技能

**方式 A：使用 `skills` CLI 一键安装（推荐）**

```bash
npx skills add 1222hxy/bnbu-skills
```

<details>
<summary><b>方式 B：手动克隆到各 AI Agent 技能目录</b></summary>

```bash
git clone https://github.com/1222hxy/bnbu-skills.git
```

将 `skills/bnbu-ispace` 复制或软链接到对应客户端的 skills 目录：

| 客户端 | 推荐目录 |
|---|---|
| **Antigravity** | `~/.gemini/config/skills/bnbu-ispace` 或 `<workspace>/.agents/skills/bnbu-ispace` |
| **Codex** | `~/.codex/skills/bnbu-ispace` |
| **Claude Code** | `~/.claude/skills/bnbu-ispace` |
| **独立 CLI** | 无需复制，直接在仓库内运行 `python skills/bnbu-ispace/scripts/ispace.py` |

</details>

### 2. 配置 `config.json`

复制模板 [`skills/bnbu-ispace/config.example.json`](skills/bnbu-ispace/config.example.json) 为 `config.json` 并填入你的 BNBU iSpace 账号与密码：

```bash
cp skills/bnbu-ispace/config.example.json skills/bnbu-ispace/config.json
```

```json
{
  "username": "your_student_id",
  "password": "your_ispace_password"
}
```

> [!TIP]
> **凭据查找优先级**（自动命中第一个存在的文件，兼容 Windows 记事本 UTF-8 BOM）：
> 1. 命令行参数 `--config <PATH>`
> 2. 环境变量 `BNBU_ISPACE_CONFIG`
> 3. 技能目录下的 `skills/bnbu-ispace/config.json`
> 4. 用户目录下的 `~/.config/bnbu-ispace/config.json`（推荐：更新技能仓库时无需反复重配）

> [!CAUTION]
> `config.json` 已加入 `.gitignore`。**切勿**将包含真实密码的 `config.json` 提交到 Git、公开分享，或在聊天窗口中要求 AI 读取打印该文件内容。

---

## 💬 使用示例

### 在 AI Agent 中直接对话

安装并配置好 `config.json` 后，直接用自然语言提问即可触发 `bnbu-ispace`：

- 「帮我看看这周 iSpace 有哪些要截止的测验和作业，按时间排一下优先级」
- 「查一下 Linear Algebra 最近一周有没有新公告或调课通知」
- 「列出 Data Structures 这门课的所有 PPT / PDF 课件并下载到本地，再打包成 ZIP」

### 直接运行命令行（CLI）

```bash
# 1. 列出已选课程
python skills/bnbu-ispace/scripts/ispace.py courses

# 2. 拉取未来 14 天的测验、作业、全部公告、章节大纲与日历
python skills/bnbu-ispace/scripts/ispace.py check --days 14

# 3. 列出某门课的全部可下载文件与作业附件
python skills/bnbu-ispace/scripts/ispace.py materials --course-name "Linear Algebra"

# 4. 精确增量下载（支持 --file-id / --file-ids-file / --module-id / --all）
python skills/bnbu-ispace/scripts/ispace.py download --course 101 --module-id 300 --output ./downloads/math

# 5. 打包并校验 ZIP（默认排除 manifest 与临时文件，写入后执行 testzip()）
python skills/bnbu-ispace/scripts/ispace.py zip --source ./downloads/math --output ./math_slides.zip
```

<details>
<summary><b>展开查看全部子命令与字段说明</b></summary>

| 子命令 | 作用 | 常用参数 |
|---|---|---|
| `courses` | 列出当前已选课程 | `--config`, `--output` |
| `check` | 拉取课程完整状态与日历 | `--course` / `--course-name`, `--days`, `--recent-days`, `--workers`, `--output` |
| `materials` | 列出单门课全部文件与内嵌链接 | `--course` / `--course-name`, `--output` |
| `download` | 保护本地修改的增量下载 | `--file-id` / `--file-ids-file` / `--module-id` / `--all`, `--output`, `--workers` |
| `zip` | 生成并校验 ZIP 压缩包 | `--source`, `--output`, `--overwrite`, `--include-manifest` |

完整 API 白名单、错误码与 JSON 字段定义请参阅 [`skills/bnbu-ispace/references/api.md`](skills/bnbu-ispace/references/api.md)。

</details>

---

## 🏗️ 只读安全架构

```mermaid
flowchart LR
    A["AI Agent / CLI"] --> B["config.json (Local Credentials)"]
    B --> C["Client (In-Memory Token)"]
    C -->|"12 Read-Only APIs Only"| D["ispace.bnbu.edu.cn (HTTPS)"]
    D --> E["Structured JSON (courses / check / materials)"]
    D --> F["Incremental Download (SHA-256 & File Checks)"]
    F --> G["Verified ZIP (testzip)"]
```

- **同源校验**：拒绝跳转到 `ispace.bnbu.edu.cn` 以外的重定向，遇到 SSO HTML 页面明确抛出 `AuthError`。
- **透明覆盖率**：接口若因权限或分页受限返回部分结果，会在 `coverage` / `warnings` / `errors` 中如实标记，避免遗漏通知或 DDL。

---

## 📦 技能列表

| Skill | 路径 | 状态 | 说明 |
|---|---|---|---|
| **bnbu-ispace** | [`skills/bnbu-ispace`](skills/bnbu-ispace) | ✅ 可用 | BNBU iSpace 只读查询、课程资料增量下载与 ZIP 打包 |
| *More BNBU Skills* | `skills/` | 🚧 欢迎 PR | 欢迎补充更多 BNBU 校园只读工具技能 |

---

## 🧪 开发与测试

仓库内置纯标准库单元测试，无需联网或真实账号即可运行：

```bash
python -m unittest discover -s skills/bnbu-ispace/tests -v
```

---

## ⚖️ 免责声明与协议

> [!NOTE]
> 本项目为学生个人维护的非官方只读辅助工具，与北师港浸大（BNBU）官方无隶属关系。使用时请遵守学校 iSpace 平台使用规范与学术诚信要求，妥善保管本地 `config.json`。

本项目基于 [MIT License](LICENSE) 开源。欢迎提 Issue 或 PR 一起完善！
