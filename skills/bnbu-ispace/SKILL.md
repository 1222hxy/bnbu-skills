---
name: bnbu-ispace
description: 查询北师港浸大 BNBU iSpace（ispace.bnbu.edu.cn）的已选课程、测验、作业、公告、课程大纲与课件资料，并按需增量下载或打包 ZIP。当用户询问学校 iSpace 课程安排、测验/作业截止时间、课程公告，或要求查找、下载、整理、打包课程资料时使用；仅只读查询与本地文件管理，不提交测验或作业。
---

# BNBU iSpace

使用随附的纯 Python 标准库统一 CLI `<skill>/scripts/ispace.py`（把 `<skill>` 替换为本技能目录的绝对路径，需 Python 3.11+）。输出文件写到用户指定的工作目录，不要写进技能目录。

脚本只做**完整只读拉取、安全增量下载和校验打包**，不做关键词过滤或资料分类猜测——请直接阅读脚本返回的完整结构化数据，再按用户需求做语义判断和文件筛选。

## 常用命令

```text
# 1. 查看已选课程
python "<skill>/scripts/ispace.py" courses

# 2. 拉取课程完整状态（测验、作业、全部公告、章节大纲、日历）
#    不指定课程时查全部已选课程；省略 --output 时直接输出 JSON 到 stdout
python "<skill>/scripts/ispace.py" check --days 14 --output "<work>/check.json"
python "<skill>/scripts/ispace.py" check --course-name "<课程名>" --days 14

# 3. 列出某门课的全部可下载文件、作业说明与内嵌链接/图片
python "<skill>/scripts/ispace.py" materials --course-name "<课程名>" --output "<work>/materials.json"

# 4. 按 fileId / moduleId / 全量增量下载（不会覆盖本地已修改或批注的文件）
python "<skill>/scripts/ispace.py" download --course <ID> --file-id <ID1> --file-id <ID2> --output "<work>/downloads/<课程>"
python "<skill>/scripts/ispace.py" download --course <ID> --module-id <模块ID> --output "<work>/downloads/<课程>"
python "<skill>/scripts/ispace.py" download --course <ID> --all --output "<work>/downloads/<课程>"

# 5. 打包 ZIP（默认排除 download-manifest.json 与临时文件，并做完整性校验）
python "<skill>/scripts/ispace.py" zip --source "<work>/downloads/<课程>" --output "<work>/<课程>.zip"
```

如需指定自定义凭据文件，可在 `courses`、`check`、`materials`、`download` 中附加 `--config "<path>/config.json"`。

## 工作原则

1. **选课解析**：`check`、`materials`、`download` 支持 `--course <ID>` 或 `--course-name <NAME>`。匹配有歧义或未命中时，先运行 `courses` 确认课程 ID，不要猜测。
2. **核对安排与公告**：
   - 时间统一为 `Asia/Shanghai (UTC+08:00)`。
   - 同时查看 `quizzes`、`assignments`、`announcements`、`sections`、`calendar` 和 `linkedQuizChecks`，附上检查时间与原文链接。
   - 留意 `coverage`、`warnings`、`errors`；若某来源为 `partial` 或 `unavailable`，明确告知用户缺口。
   - 公告中的图片或外链见 `assets` / `linkedAssets`，需要时提醒用户按原链接核对。
3. **筛选与下载**：
   - 先运行 `materials`，结合 `section`、`module`、`filename`、`sources` 和 `assignments` 的说明，自行判断哪些文件符合用户意图（例如只要课件、只要题目、排除视频等），再用 `--file-id`（数量多时可用 `--file-ids-file`）或 `--module-id` 精确下载。
   - 仅在用户明确要求整门课全部资料时使用 `--all`。
   - 下载完成后检查输出中的 `summary`、`failures` 和 `coverage` 再汇报结果。
   - 远端未变更但本地已有批注/修改的文件会被保留并计入 `skippedLocalModified`；远端确有更新且与本地冲突时，新版本会另存为 `.remote-...`。
4. **认证与只读边界**：
   - 凭据按以下优先级从本地 `config.json` 读取：`--config` 参数 → 环境变量 `BNBU_ISPACE_CONFIG` → `<skill>/config.json` → `~/.config/bnbu-ispace/config.json`（格式见 `<skill>/config.example.json`）。
   - 令牌仅保留在内存；**严禁读取、打印或在聊天、命令、输出文件中暴露 `config.json` 里的密码或令牌**。
   - 凭据报错会在 stderr 返回结构化 `errorType`（如 `config_not_found`、`config_invalid_json`、`credential_missing_username`、`credential_missing_password`、`AuthError`），据此提示用户自行创建或修正 `config.json`，或确认账号/SSO 状态。
   - 仅限只读查询与本地资料管理：不开始/提交测验、不提交作业、不发帖（允许只读查看本人已完成测验的作答回看）。接口与字段详情见 [references/api.md](references/api.md)。
