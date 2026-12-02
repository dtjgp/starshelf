<img src="docs/icon.png" width="128" alt="Starshelf 图标">

# starshelf

[English](README.md) · **简体中文**

批量整理 **GitHub Star Lists**。GitHub 网页一次只能改一个仓库的归属；starshelf 可以一次新建、改名、
删除列表，并批量加入、移动、移出几百个已 star 的仓库。可以用本地网页、macOS 小程序或命令行操作。

![全部 star](docs/screenshots/all-stars.png)

## 功能

- **先改草稿，再应用。** 所有修改都先进入本地草稿（自动保存，可以撤销和重做）。
  只有在预览里点「应用到 GitHub」，才会写入 GitHub。
- **先预览。** 预览会列出要新建、改名、删除的列表，以及每个归属有变化的仓库。
- **每次写入前自动备份。** 每次应用前都会保存 GitHub 上的当前状态，可以在「备份」里一键恢复
  （命令行用 `star_lists.py restore`）。
- **可中断、可继续。** 写到一半出错（网络、限流）时，再应用一次即可，会从当前进度继续。
  写完后会重新读取 GitHub 核对结果。
- **不会误取消 star。** 只有你明确标记「取消 star」的仓库才会被取消：预览里单独列出，必须勾选确认，
  并且在最后一步才执行。以后从备份恢复时会重新 star（star 时间会变成恢复当天）。
- **按名称、简介与 GitHub Topics 搜索筛选。** 支持自由词与组合前缀（`lang:python`、`in:EdgeAI`、
  `in:"LLM related"`、`-in:any`、`archived`、`pushed:<2024`），并且跨搜索保留已勾选仓库方便批量归类。
- **可选的 AI 助手。** 在右侧对话面板里直接对 AI 说「把量化相关的仓库移到 Finance」
  「把 FunProjects 按主题拆成三个列表」，每次回答都作为一步可撤销的修改写进草稿。AI 只会改草稿。
  通过本机的 **Claude Code**、**Codex** 或 **Antigravity** 运行，使用它们自己的会员订阅，不需要 API key，也不会另外收费。
- **中文或英文界面。** 顶部栏最右侧一个开关即可切换整个界面，见[界面语言](#界面语言)。

![预览修改](docs/screenshots/preview.png)

## 需要什么

- Python 3.9 或更新版本。
- 带 `user` 权限的 GitHub token。最简单的方式是安装 [GitHub CLI](https://cli.github.com/)，
  运行 `gh auth login` 登录，再运行 `gh auth refresh -h github.com -s user`。也可以设置 `GH_TOKEN`。
- `pip install pyyaml`：只有命令行的 `layout.yaml` 流程需要。
- 可选（AI 功能）：用会员账号登录好的 `claude`（Claude Code）、`codex`（Codex）或 `agy`（Antigravity）命令。

## 快速开始

```bash
git clone https://github.com/dtjgp/starshelf.git
cd starshelf
python3 star_lists_ui.py          # 在浏览器打开 http://127.0.0.1:8765/#t=<本次运行的密钥>
```

数据（备份、草稿、日志）保存在脚本旁边的 `stars_backup/` 里。用 `--dir` 可以换一个文件夹。

### macOS 小程序

```bash
cd app && ./build_app.sh --install    # 需要 Xcode Command Line Tools；安装为「Starshelf.app」
```

小程序是围绕同一个本地网页的原生 macOS 窗口，内置完整原生菜单与快捷键（`⌘F` 搜索、`⌘N` 新建列表、
`⌘1`–`⌘3` 切换视图、`⌘I` AI 助手、`⌘↩` 预览修改、`⌘R` 从 GitHub 重新读取、`⌘Z`/`⇧⌘Z` 撤销/重做、
`⌘/` 快捷键速查）。数据默认保存在
`~/Library/Application Support/Starshelf`。要换文件夹：

```bash
defaults write io.github.dtjgp.starshelf SLDataDir "~/path/to/folder"
```

在 macOS 26 及以后的系统上，如果用 Xcode 26 或更新版本构建，图标会跟随「系统设置 → 外观 → 图标和小组件样式」
（默认、深色、透明、着色）自动变化；更早的 macOS 显示经典图标。构建出的 App 是 ad-hoc 签名，只适合在你自己的 Mac 上用。从别处下载的副本会被 Gatekeeper 拦下，
请自己构建。

### 命令行

```bash
python3 star_lists.py export     # 备份，并生成可编辑的 stars_backup/layout.yaml
# 编辑 layout.yaml：在列表之间移动仓库行，改名、删除或新增列表块；
# 把仓库行剪切到 `unstar:` 下 = 取消它的 star
python3 star_lists.py plan       # 只预览，不写入
python3 star_lists.py apply      # 询问确认 → 备份 → 写入 → 核对
python3 star_lists.py restore stars_backup/snapshots/<文件>.json
```

使用 `--yes` 时，如果计划里有取消 star，还必须加 `--allow-unstar`。

![取消 star 需要确认](docs/screenshots/unstar-confirm.png)

## AI 助手

点击「AI 助手」后在右侧打开对话面板。用自然语言说要怎么改——小到移动一个仓库，大到重新设计全部列表。
需求不清楚时，AI 会先反问。

- 每次回答是一段简短说明（必要时用**加粗**和项目列表），下面附**变更卡片**：每个列表一行，标出 `+N` / `−N`、
  新建 / 改名 / 删除，以及取消 star 的仓库；点开一行可点击任意仓库直达定位、点列表名跳转，或仅撤销该列表的改动。
- 常规小改动直接作为一步可撤销修改写入草稿；高影响改动（涉及 15 个以上仓库，或包含 `unstar` / `delete_list`）
  会先展示待应用卡片，点「应用到草稿」再落盘。生成过程中可随时点「停止」取消。
- 「新对话」用来换话题：之前的消息仍然留在面板里可以翻看，但不再发给 AI；输入框下方会显示 AI 参考了最近几条消息。
- 应用到 GitHub 或「重新读取」后，当时的对话会自动存档。「历史」里可以只读查看最近 10 段对话及其改动；
  记录只保存在本机浏览器里，可以一键清除。
- 拖动面板左边缘可以调宽或调窄（也可以选中边缘后按 ← / →，双击恢复默认），宽度会被记住。

![AI 助手](docs/screenshots/ai-assistant.png)

在面板里选择后端：

| 后端 | 用什么 | 说明 |
|---|---|---|
| Claude Code（默认） | `claude -p`，使用 Claude Code 的登录 | 不开任何工具、不加载 MCP 服务器和用户设置。 |
| Codex | `codex exec`，使用 Codex / ChatGPT 的登录 | 在空文件夹的只读沙箱里运行，但无法完全关掉它的工具；页面会显示安全提示。 |
| Antigravity | `agy`（`stream-json`），使用 Antigravity 的登录 | 空文件夹、终端沙箱及拒绝工具的会话设置，但无法确认工具和 MCP 已全部禁用；页面会显示安全提示。 |

可以用 `STAR_LISTS_CLAUDE_MODEL`、`STAR_LISTS_CODEX_MODEL`、`STAR_LISTS_AGY_MODEL`（默认 `gemini-4-neon-high`）更换模型。每次调用都计入对应工具的会员用量限额；
Starshelf 会从命令的环境变量里去掉 API key，确保使用的是会员登录。

## 界面语言

界面支持**简体中文**和**英文**（English）。在顶部栏最右侧（「预览修改」旁边）的开关里选择，页面会立即
重新显示，草稿、已选的仓库和打开的面板都保持不变。

- **会跟着切换的内容：** 网页上所有按钮、对话框和提示；本地服务器返回的信息（错误、应用进度、预览里的警告）；
  AI 助手的回复和设置说明；在 macOS 小程序里还包括菜单、退出确认框和启动页面。
- **第一次打开时**（还没有选过），语言由启动方式决定：macOS 小程序跟随系统语言，`star_lists_ui.py`
  根据 `LANG` / `LC_ALL` 或 `--lang en|zh`。都没有时跟随浏览器语言。
- **选择会被记住**（按浏览器保存；小程序还会存到用户默认设置 `SLLanguage`）：
  ```bash
  defaults write io.github.dtjgp.starshelf SLLanguage zh    # 或 en
  ```
- **不会翻译的内容：** 你自己的数据（仓库简介、列表名）、已经写下的对话记录、技术性的写入日志和 GitHub 返回的
  错误原文（始终是英文），以及命令行工具（英文）。

## 隐私与安全

- 网页只在 `127.0.0.1` 上提供；每个 API 请求都要带本次运行的密钥，并检查 Host 和 Origin。
  GitHub token 只留在本机的 Python 进程里。
- 数据只会发给 GitHub。使用 AI 助手时，仓库名、语言、简介和列表名会发给你选择的 AI 服务
  （Anthropic、OpenAI 或 Google）。GitHub token 不会发给任何 AI 服务。

## 测试

所有测试都用内存里的假 GitHub，不联网，也不需要 token。

```bash
pip install pyyaml playwright && python3 -m playwright install chromium
python3 tests/test_engine.py
python3 tests/test_lifecycle.py
python3 tests/test_ai.py
python3 tests/test_ui.py          # 在虚构账号上的浏览器点击测试（中文和英文）
python3 tests/make_screenshots.py # 重新生成 README 截图（docs/screenshots 为中文，docs/screenshots/en 为英文）
```

## 限制

- GitHub Lists 仍是公开预览功能，API 可能会变。
- GitHub 限制写入速度：starshelf 每次写入间隔约 1 秒，几百处修改需要几分钟。
- 在 macOS 上测试过。网页和命令行在 Linux 上应该也能用；Windows 没有测试过。

## 许可证

[MIT](LICENSE)
