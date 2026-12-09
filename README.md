# QQMemeManager · QQNT 表情包工坊（原生桌面版）

一个使用 **Python + PySide6 (Qt 6)** 设计并构建的现代化 QQNT 表情包管理工具，支持多源拉取导出、拖拽排序、批量清理与有序导入。结合 **QQNT 本地数据目录直读** 与 [SnowLuma](https://github.com/TomyJan/SnowLuma) 的 OneBot v11 / WebUI 接口，可独立打包为单文件 `MemeManager.exe`（当前版本 `v0.3.0`）。

---

## 核心功能

### 1. 导出区（多源拉取 · 导出备份 · 批量删除）
- **双源拉取自由切换**：
  - **本地 QQNT 账号**：参考 [QQFavoriteExtract](https://github.com/VanillaNahida/QQFavoriteExtract) 思路自动探测 `UserDataInfo.ini` 与已登录 QQNT 账号，支持顶部下拉框切换 QQ 账号与表情分类（`personal_emoji`、`marketface` 等），支持 APNG 转 GIF、MarketFace `.gif` XOR 解密还原及昵称查询缓存。
  - **SnowLuma 云端**：通过 `fetch_custom_face_detail` 拉取云端收藏，支持备注修改（`modify_custom_face`）、单项置顶（`move_custom_face_to_front`）及批量删除（`delete_custom_face`）。
- **实时拉取进度条**：拉取与解码缩略图期间实时显示进度条与百分比，完成后自动隐藏。
- **检索与批量选择**：支持关键词搜索、状态筛选（`全部` / `无备注` / `重复MD5`），支持**按住 Ctrl 进行多选**、Shift 连选、框选及「全选 / 反选 / 选重复 / 清空选」。
- **导入导出联动**：支持导出 `.zip` 压缩包或本地目录（自动生成编号文件名与 `manifest.json` 清单），也可直接读取本地导出目录恢复排序与备注送入工作区。

### 2. 工作区（拖拽排序 · 缩放预览 · 编排同步）
- **大视野默认布局**：启动默认最大化窗口，压缩左右两栏为紧凑宽度，将主屏视觉空间优先留给工作区。
- **灵活排序与缩放**：
  - 支持卡片拖拽重排（可按住 Ctrl 多选同时拖移）、置顶 / 置底、按备注排序、**按名称排序**、**按时间排序**（点击在正序 `↑` 与逆序 `↓` 间切换）、倒序反转与 MD5 去重；
  - 工具栏右侧与网格内（`Ctrl + 滚轮`）均支持表情包**缩略图放大与缩小**（`82px ~ 242px`，点击百分比按钮一键恢复默认 `100%` 并记忆偏好）。
- **同步排序到 QQ 收藏夹**：针对 QQNT 协议仅支持单项置顶的特性，通过最长有序后缀算法规划最少 `move_custom_face_to_front` 操作步数并同步备注修改。

### 3. 上传区（批量有序导入已登录 QQ）
- 底部实时明确提示**「将导入已登录账号「...」的 QQ 收藏」**，与顶部已登录状态保持同步。
- 支持拖拽图片/文件夹、选图、`Ctrl+V` 剪贴板直接粘贴截图/表情、以及从工作区按序送入。
- 支持 **MD5 查重跳过**、**倒序保序上传**（保证列表 `#1` 最终位居 QQ 收藏夹最前方）、以及**导入完成后二次拉取核验**。

### 4. SnowLuma 自动安装、后台托管与一键换号
- **开箱即用**：软件启动时自动检测本地 SnowLuma；如未找到，可自动从 GitHub Releases 下载并安装到 `.exe` 运行目录的 `SnowLuma/` 下并后台静默启动。
- **一键换号（`换号` 弹窗）**：
  - 自动汇总 SnowLuma 在线账号、运行中未接入 QQ 进程（含多开 PID）、历史 `onebot_<uin>.json` 配置及本机已登录 QQ；
  - 单 QQ 切号可直接点击「重新检测当前连接」；多开 QQ 场景选中目标 QQ 后自动通过 WebUI 注入进程、分配无冲突端口并热重载接入；
  - 支持自动从配置与 SnowLuma 日志读取、填充并自动升级 `mustChangePassword` 初始管理密码，内置「显示 / 隐藏」切换。

### 5. 「关于本项目」与在线自动更新
- 顶部视图切换栏提供独立的 **「关于本项目」** 页面，置顶展示**检查更新与在线升级卡片**，支持自动对比 GitHub Releases 最新版本、带镜像回退的后台下载进度展示，并在下载新版 `MemeManager.exe` 后自动替换重启更新。
- 页面同时展示当前版本、技术栈、作者主页（[GrainRR](https://github.com/GrainRR)）、[项目仓库](https://github.com/GrainRR/QQMemeManager) 与 Releases / 反馈快捷入口。

---

## 快速使用（Windows 发行版）

1. 前往 [GitHub Releases](https://github.com/GrainRR/QQMemeManager/releases) 下载最新发布的 `MemeManager.exe`。
2. 建议单独放在一个英文/中文文件夹中双击运行：
   - **仅本地导出图片**：软件默认会自动扫描本机已登录 QQ 账号与本地表情目录，下拉选号后即可预览与导出。
   - **云端同步 / 批量删改与导入 QQ 收藏**：首次打开若本机无 SnowLuma，软件会自动下载安装并启动 SnowLuma（若尚未在 SnowLuma 接入 QQ，可点击顶部「换号」或「打开 SnowLuma 控制台」接入已登录的桌面 QQ）。

---

## 项目结构

```text
QQMemeManager/
├── app/
│   ├── main.py                 # 应用入口（支持 --data-dir）
│   ├── core/
│   │   ├── app_updater.py      # 版本元信息、GitHub Releases 检查与 EXE 自更新
│   │   ├── image_utils.py      # 图片格式识别、MD5 与安全文件名处理
│   │   ├── local_qq_scanner.py # QQNT 本地账号扫描、表情读取与 APNG/MarketFace 解码
│   │   ├── models.py           # 配置、账号、工作区与队列数据模型
│   │   ├── reorder_planner.py  # 最少置顶步数排序规划算法
│   │   ├── snowluma_client.py  # OneBot custom_face HTTP 后端客户端
│   │   ├── snowluma_runtime.py # SnowLuma 运行时探测、自动下载安装与进程托管
│   │   ├── snowluma_webui.py   # SnowLuma WebUI 鉴权、日志密码提取与多账号切换
│   │   ├── storage.py          # 配置持久化、媒体缓存、工作区存储与 ZIP 打包
│   │   └── workers.py          # PySide6 QThread 后台任务工人
│   └── ui/
│       ├── main_window.py      # 主窗口布局、导航切换与三区工作台联动
│       ├── about_page.py       # 「关于本项目」页面（置顶在线更新、项目简介与作者信息）
│       ├── export_zone.py      # 导出区面板
│       ├── workspace_zone.py   # 工作区面板（排序、缩放、拖拽编排）
│       ├── upload_zone.py      # 上传区面板
│       ├── meme_grid.py        # 高性能卡片网格、动态缩放与拖拽交互
│       ├── dialogs.py          # 设置、换号、大图/动图预览、导出与任务监控弹窗
│       └── theme.py            # 深色 / 浅色主题样式与自绘图标
├── assets/                     # 应用图标与 UI 静态资源
├── tests/                      # 单元测试（含 fake_backend / app_updater）与 PySide6 集成测试
├── MemeManager.spec            # PyInstaller 单文件打包配置
├── pyproject.toml              # 项目元信息与 pytest 配置
└── requirements.txt            # Python 依赖清单
```

---

## 开发、测试与打包

```bash
# 1. 安装依赖（需 Python >= 3.11）
pip install -r requirements.txt

# 2. 源码运行
python -m app.main

# 3. 运行全套单元与桌面 UI 测试
python -m pytest -v

# 4. 打包独立单文件 dist/MemeManager.exe
python -m PyInstaller --noconfirm MemeManager.spec
```

---

## 致谢与声明

- 协议与进程桥接能力由 [SnowLuma](https://github.com/TomyJan/SnowLuma) 提供支持。
- 本地 QQNT 收藏目录与缓存结构解析思路参考自 [QQFavoriteExtract](https://github.com/VanillaNahida/QQFavoriteExtract)。
- 本工具仅用于个人 QQ 表情包的本地备份、整理与管理，请勿用于任何违规用途。
