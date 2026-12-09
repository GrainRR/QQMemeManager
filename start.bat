@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

if not exist "node_modules" (
  echo [MemeManager] 首次运行，正在安装依赖...
  call npm install
  if errorlevel 1 exit /b 1
)

if not exist "client\dist\index.html" (
  echo [MemeManager] 正在构建前端界面...
  call npm run build
  if errorlevel 1 exit /b 1
) else if not exist "server\dist\index.js" (
  echo [MemeManager] 正在构建后端服务...
  call npm run build
  if errorlevel 1 exit /b 1
)

echo [MemeManager] 启动本地服务 http://127.0.0.1:3456 ...
start "" http://127.0.0.1:3456
node server\dist\index.js
