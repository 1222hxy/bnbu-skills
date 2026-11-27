# BNBU iSpace API 与数据结构参考

## 站点与认证

- 站点固定为 `https://ispace.bnbu.edu.cn`，拒绝跨源重定向，防止凭据或令牌外泄。
- 仅使用 Python 3.11+ 标准库，无第三方依赖，跨平台支持 Windows / macOS / Linux。
- 认证方式：读取本地 `config.json` 中的 `username` 与 `password`（兼容 UTF-8 与 UTF-8 BOM），调用 `/login/token.php`（`service=moodle_mobile_app`）换取内存令牌。
- `config.json` 查找优先级：
  1. CLI 参数 `--config <PATH>`（或 `Client(config_path=...)`）
  2. 环境变量 `BNBU_ISPACE_CONFIG`
  3. 技能目录下的 `<skill>/config.json`
  4. 用户配置目录下的 `~/.config/bnbu-ispace/config.json`
- 凭据错误码（stderr JSON `errorType`，退出码 `2`）：
  - `config_not_found`：未找到 `config.json`。
  - `config_read_error`：配置文件存在但无法读取。
  - `config_invalid_json`：配置文件不是合法 JSON 对象。
  - `credential_missing_username` / `credential_missing_password`：缺少非空字符串 `username` 或 `password`。
- `AuthError`（退出码 `1`）：凭据被拒绝或站点跳转至 SSO HTML 页面。

## 只读 Moodle Web Service 白名单

`Client.call()` 仅允许以下只读函数：

| 用途 | 函数 |
|---|---|
| 用户信息与选课 | `core_webservice_get_site_info`、`core_enrol_get_users_courses` |
| 课程大纲与模块 | `core_course_get_contents`、`core_course_get_course_module` |
| 测验、个人作答状态、回看与访问条件 | `mod_quiz_get_quizzes_by_courses`、`mod_quiz_get_user_attempts`、`mod_quiz_get_attempt_review`、`mod_quiz_get_quiz_access_information` |
| 作业说明与教师附件 | `mod_assign_get_assignments` |
| 课程公告板与全部帖子 | `mod_forum_get_forums_by_courses`、`mod_forum_get_forum_discussions` |
| 课程与个人日历 | `core_calendar_get_calendar_events` |

## `check` 输出结构

`check` 返回完整结构化数据，不做关键词过滤：

- 顶层：`checkedAt`、`windowStart`、`windowEnd`、`timezone`（`Asia/Shanghai (UTC+08:00)`）、`courses`、`calendar`、`errors`、`coverage`。
- 每门课（`courses[]`）：
  - `quizzes[]`：测验元数据、`opens`/`closes`/`status`（`open_now`、`upcoming`、`later`、`recently_closed`、`past`、`no_dates`、`details_unavailable`）、`timeLimitMinutes`、`allowedAttempts`（`0` 表示不限次数），非 `past` 测验附带本人 `attempts` 与 `access`。
  - `assignments[]`：作业名称、`allowSubmissionsFrom`、`dueDate`、`cutoffDate`、`description`、`url`、`attachmentCount`。
  - `announcements[]`：课程 `type=news` 公告板的全部帖子（按页拉取，每页 30 条，最多 10 页，去重），含 `title`、`text`、`modifiedAt`、`url`、`assets`。
  - `announcementBoards[]`：各公告板分页读取状态与停止原因（`end_of_board`、`page_limit`、`repeated_page`、`request_failed`、`api_warnings`）。
  - `sections[]`：完整课程章节和模块列表（名称、类型、描述、可见性、日期）。
  - `linkedQuizChecks[]`：公告或说明里引用、但不在本课测验清单中的 `/mod/quiz/view.php?id=...` 补充查询结果。
  - `linkedAssets[]`：正文中提取的同源链接、图片与附件（已剥离敏感查询参数）。
  - `coverage`：各子来源覆盖状态（`complete`、`partial`、`unavailable`）。

## `materials`、`download` 与 `zip`

- `materials` 合并 `core_course_get_contents` 的 `type=file` 资源与 `mod_assign_get_assignments` 的 `introattachments`/`introfiles`。
  - `fileId` 由 `courseId` 和规范化的 `/webservice/pluginfile.php/...` 路径 SHA-256 截断生成（`f_` + 24 位十六进制），与查询参数无关。
  - 同一文件出现在多个入口时会合并 `sources[]`，包含 `type`（`course_resource`、`assignment_attachment`、`assignment_description_file`）、`section`、`module`、`moduleId`、`moduleType`、`url`。
- `download`：
  - 支持 `--file-id`（可重复）、`--file-ids-file`（每行一个 ID，支持 `#` 注释）、`--module-id`（可重复）或 `--all`，互斥选择。
  - 路径自动规避 Windows 保留名与 260 字符 `MAX_PATH` 限制；校验文件大小、PDF 头（前 1024 字节含 `%PDF-`）与 Office ZIP 完整性（`.docx`/`.xlsx`/`.pptx`）。
  - 增量记录保存在目标目录的 `download-manifest.json`（兼容旧版 `moduleId:filepath:filename` 键并自动迁移为 `fileId`）。
  - 本地已修改/批注且远端未变更的文件直接跳过并保留（`skippedLocalModified`）；远端更新且与本地冲突时，新文件另存为 `<stem>.remote-<UTC时间戳>-<短ID><suffix>`。
  - 失败项记录 `fileId`、`filename`、`errorType` 和完整安全 `message`。
- `zip`：
  - 默认跳过 `download-manifest.json`、`*.part`、`*.tmp`（可用 `--include-manifest` 包含 manifest）。
  - 支持 `--overwrite` 原子替换；写入后执行 `ZipFile.testzip()` 校验完整性。

## 程序复用

将 `<skill>/scripts` 加入 `sys.path` 后，直接 `import ispace` 即可使用 `Client`、`IspaceError`、`CredentialError`、`AuthError`、`load_credentials`、`get_enrolled_courses`、`resolve_course`、`check_courses`、`inventory`、`select_files`、`download`、`create_zip`。
