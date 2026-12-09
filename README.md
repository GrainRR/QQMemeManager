# MemeManager · QQNT 表情包工坊（原生桌面版）

基于 **Python + PySide6 (Qt 6)** 实现的纯原生 Windows 桌面图形化工具（非网页版），结合 **本地 QQNT 目录直读** 与 [SnowLuma](https://github.com/TomyJan/SnowLuma) 的 OneBot v11 / WebUI 接口管理 QQNT 收藏表情，可打包为独立单文件 `MemeManager.exe`。

## 核心功能

1. **导出区（QQ 收藏拉取 / 导出 / 批量删除）**
   - **本机 QQ 账号直读**：自动扫描 `UserDataInfo.ini` / 已登录 QQNT 账号并支持下拉切换 QQ 号与表情分类（个人收藏表情 / MarketFace 等），带实时拉取与缩略图进度条。
   - **SnowLuma 协议拉取**：通过 `fetch_custom_face_detail` 拉取收藏并支持大图/动图（`QMovie` & APNG）预览、备注修改（`modify_custom_face`）及批量删除（`delete_custom_face`）。
   - 支持关键词检索、筛选（「全部」「无备注」「重复MD5」）、导出 `.zip` 或本地文件夹（含 `manifest.json` 元数据），以及从导出目录送入工作区。

2. **工作区（拖拽排序与自由编排）**
   - 网格卡片拖拽排序，支持多张拖移、文件/目录拖入、按备注排序、按名称排序、按时间排序（点击切换正序 `↑` / 逆序 `↓`）、倒序反转与 MD5 去重。
   - **同步排序到 QQ 收藏夹**：针对 QQ 协议仅支持单项置顶的特性，采用最长有序后缀规划最少 `move_custom_face_to_front` 步数同步排序与备注。

3. **上传区（批量导入 QQ 收藏）**
   - 支持拖放图片/文件夹、文件选择、`Ctrl+V` 剪贴板粘贴及从工作区按序送入；底部实时注明**将导入右上角当前登录账号的 QQ 收藏**。
   - 自动计算 MD5 查重，支持「跳过已有」「倒序保序上传（使 #1 最终居首）」以及「上传后二次核验」。

4. **SnowLuma 自动托管、自动安装与一键换号**
   - 启动时自动检测本地 SnowLuma（缺失时可自动下载安装至运行目录并后台启动）。
   - 右上角提供 **`换号`** 弹窗：支持单 QQ 重连切换以及多开 QQ 场景下通过 WebUI 自动注入进程、分配无冲突本地 OneBot 端口并热重载切换。
   - 支持 **Mock 本地演示模式**（顶部「换号」或「设置」可随时切换，或使用 `--mock` 启动）。

## 项目结构

```text
MemeManager/
├── app/
│   ├── main.py                 # 应用入口
│   ├── core/
│   │   ├── image_utils.py      # 图片格式探测、MD5 与文件名处理
│   │   ├── local_qq_scanner.py # QQNT 本地账号探测、表情扫描与 APNG/MarketFace 解码
│   │   ├── models.py           # 配置、账号与表情数据结构
│   │   ├── reorder_planner.py  # 最少置顶步数排序规划算法
│   │   ├── snowluma_client.py  # OneBot custom_face HTTP 后端与 Mock 后端
│   │   ├── snowluma_runtime.py # SnowLuma 运行时探测、安装与进程托管
│   │   ├── snowluma_webui.py   # SnowLuma WebUI 鉴权客户端与多账号切换
│   │   ├── storage.py          # 配置、媒体缓存、工作区持久化与 ZIP 打包
│   │   └── workers.py          # QThread 后台任务工人
│   └── ui/
│       ├── main_window.py      # 主窗口与三区工作台联动
│       ├── export_zone.py      # 导出区面板
│       ├── workspace_zone.py   # 工作区面板
│       ├── upload_zone.py      # 上传区面板
│       ├── meme_grid.py        # 自绘卡片网格、动图与拖放模型
│       ├── dialogs.py          # 设置、换号、大图预览、导出与任务日志弹窗
│       └── theme.py            # 深浅色主题样式与图标绘制
├── assets/                     # 应用图标与复选框资源
├── tests/                      # 单元与 PySide6 桌面端集成测试
├── MemeManager.spec            # PyInstaller 单文件打包配置
├── pyproject.toml
└── requirements.txt
```

## 开发与打包 `.exe`

```bash
# 安装依赖
pip install -r requirements.txt

# 源码运行（或带 --mock 进入演示模式）
python -m app.main
python -m app.main --mock

# 运行全部测试
python -m pytest -v

# 打包单文件 dist/MemeManager.exe
python -m PyInstaller --noconfirm MemeManager.spec
```
