# MemeManager · QQNT 表情包工坊（原生桌面版）

基于 **Python + PySide6 (Qt 6)** 实现的纯原生 Windows 桌面图形化工具（非网页版），通过 [SnowLuma](https://github.com/TomyJan/SnowLuma) 的 OneBot v11 HTTP 接口管理 QQNT 收藏表情，可打包为独立单文件 `MemeManager.exe`。

## 核心功能

1. **导出区（QQ 收藏接收 / 导出 / 批量删除）**
   - 从 SnowLuma 拉取 QQ 账号收藏表情（`fetch_custom_face_detail`），本地多线程异步拉取与缓存原图。
   - 支持关键词检索、筛选（「全部」「无备注」「重复MD5」）、Shift/Ctrl 多选、框选、右键菜单、大图与动图（`QMovie`）预览及备注修改（`modify_custom_face`）。
   - **批量删除 QQ 收藏**：支持多选与二次确认，带间隔限流的后台队列逐条调用 `delete_custom_face` 并自动刷新核验。
   - **导出收藏表情包**：支持导出 `.zip` 压缩包或导出到本机文件夹（保留序号前缀及 `manifest.json` 元数据清单）。
   - **接收本地导出目录**：可直接读取此前导出的目录恢复顺序与备注送入工作区。

2. **工作区（拖拽排序与自由编排）**
   - 原生网格卡片拖拽排序，支持多张同时拖移、系统文件管理器图片拖入、扫描本地目录、按备注排序、倒序反转、MD5 去重与快捷置顶/置底。
   - **同步排序到 QQ 收藏夹**：针对 QQ 协议（`0x902f_1` + `0x902e_1`）仅支持单项置顶的特性，使用最长有序后缀子序列算法规划最少 `move_custom_face_to_front` 步数并同步备注。
   - 可将排好顺序的表情包按序送入上传区。

3. **上传区（批量导入 QQ 收藏）**
   - 支持系统资源管理器拖放图片/文件夹、文件选择器、`Ctrl+V` 剪贴板粘贴图片、以及从工作区按序接收。
   - 自动计算 MD5 并与当前 QQ 收藏查重，支持「跳过已存在」「保持队列排列顺序（自动倒序上传，使 #1 居于 QQ 最前）」及「上传后二次拉取校验」。

4. **内置 Mock 演示模式**
   - 无 QQ/SnowLuma 环境时可在顶部「设置」切换为 **Mock 演示模式**（或命令行带 `--mock` 启动），完整体验所有流程。

## 开发与打包 `.exe`

```bash
# 安装依赖
pip install -r requirements.txt

# 源码运行（默认连接本地 SnowLuma；加 --mock 可直接演示）
python -m app.main
python -m app.main --mock

# 运行单元与 UI 自动化测试
pytest -v

# 使用 PyInstaller 打包为独立单文件 dist/MemeManager.exe
pyinstaller --noconfirm MemeManager.spec
```
