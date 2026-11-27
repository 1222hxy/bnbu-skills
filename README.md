# BNBU Skills

面向北师港浸大（BNBU）同学的 AI Agent Skills 技能合集，兼容 Antigravity、Codex、Claude Code 等支持 `SKILL.md` 规范的客户端，也可作为独立 Python CLI 直接使用。

## 技能列表

| Skill | 目录 | 简介 | 依赖 |
|---|---|---|---|
| `bnbu-ispace` | [`skills/bnbu-ispace`](skills/bnbu-ispace) | 只读查询 BNBU iSpace 课程、测验、作业、公告与大纲，增量下载课件并校验打包 ZIP | Python 3.11+（零第三方依赖） |

---

## `bnbu-ispace` 核心特性

- **严格只读安全边界**：客户端内置只读 Moodle Web Service 白名单，绝不执行开始/提交测验、提交作业、发帖等写操作；拒绝跨源重定向并自动清洗敏感查询参数。
- **跨平台零依赖**：纯 Python 3.11+ 标准库实现，Windows / macOS / Linux 均可直接运行。
- **完整结构化查询**：一次拉取已选课程、测验（含开放/截止时间与个人作答状态）、作业、全部课程公告、章节大纲与日历，不做脆性关键词过滤，由 AI 按语义整理。
- **保护本地批注的增量下载**：通过 `download-manifest.json` 校验哈希，本地已批注/修改的课件不会被覆盖；远端更新且冲突时另存为 `.remote-*` 副本；自动校验文件大小、PDF 文件头与 Office ZIP 完整性，并规避 Windows 保留名与长路径限制。
- **校验打包 ZIP**：默认排除 manifest 与临时文件，写入后自动执行 `testzip()` 完整性检查。

---

## 安装方式

### 方式 1：使用 `skills` CLI 安装（推荐）

```bash
npx skills add 1222hxy/bnbu-skills
```

### 方式 2：手动克隆安装

```bash
git clone https://github.com/1222hxy/bnbu-skills.git
```

将 `skills/bnbu-ispace` 复制（或软链接）到你使用的 Agent 技能目录：

- **Antigravity**：`~/.gemini/config/skills/bnbu-ispace` 或 `<workspace>/.agents/skills/bnbu-ispace`
- **Codex**：`~/.codex/skills/bnbu-ispace`
- **Claude Code**：`~/.claude/skills/bnbu-ispace`

### 方式 3：直接作为命令行工具使用

克隆仓库后无需安装任何依赖，直接运行 `python skills/bnbu-ispace/scripts/ispace.py` 即可。

---

## 配置 iSpace 凭据

复制模板文件 [`skills/bnbu-ispace/config.example.json`](skills/bnbu-ispace/config.example.json) 为 `config.json`：

```bash
cp skills/bnbu-ispace/config.example.json skills/bnbu-ispace/config.json
```

填入你的 BNBU iSpace 账号与密码：

```json
{
  "username": "你的学号/用户名",
  "password": "你的 iSpace 密码"
}
```

### 配置文件查找优先级

按顺序查找第一个存在的文件：

1. 命令行参数 `--config <PATH>`
2. 环境变量 `BNBU_ISPACE_CONFIG`
3. 技能目录下的 `skills/bnbu-ispace/config.json`
4. 用户目录下的 `~/.config/bnbu-ispace/config.json`（推荐：重装或更新技能仓库时不易丢失配置）

> **安全提示**：`config.json` 已加入 `.gitignore`，切勿将包含真实账号密码的 `config.json` 提交到 Git 或分享给他人。

---

## 使用示例

### 在 AI Agent 中直接提问

- 「帮我看看这周 iSpace 有哪些要截止的作业和测验」
- 「查一下 Linear Algebra 最近有什么新公告」
- 「列出 Data Structures 这门课的所有课件 PDF 并下载到本地文件夹，再打包成 ZIP」

### 直接运行 CLI

```bash
# 1. 查看已选课程
python skills/bnbu-ispace/scripts/ispace.py courses

# 2. 查看未来 14 天的测验、作业、公告、大纲与日历
python skills/bnbu-ispace/scripts/ispace.py check --days 14

# 3. 列出某门课的全部可下载资料
python skills/bnbu-ispace/scripts/ispace.py materials --course-name "Linear Algebra"

# 4. 按文件 ID / 模块 ID / 全量增量下载
python skills/bnbu-ispace/scripts/ispace.py download --course 101 --file-id f_xxx --output ./downloads/course_101
python skills/bnbu-ispace/scripts/ispace.py download --course 101 --all --output ./downloads/course_101

# 5. 打包并校验 ZIP
python skills/bnbu-ispace/scripts/ispace.py zip --source ./downloads/course_101 --output ./course_101.zip
```

更多字段与接口说明见 [`skills/bnbu-ispace/references/api.md`](skills/bnbu-ispace/references/api.md)。

---

## 运行测试

```bash
python -m unittest discover -s skills/bnbu-ispace/tests -v
```

---

## 免责声明

本项目为学生个人维护的非官方只读辅助工具，与北师港浸大（BNBU）官方无隶属关系。使用时请遵守学校 iSpace 平台规范与学术诚信要求，妥善保管个人凭据文件。

## License

[MIT](LICENSE)
