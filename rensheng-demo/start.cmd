@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Starting 人生岔路口 demo ...
echo Open http://localhost:8787 in your browser.
"C:\Users\ASUS\.workbuddy\binaries\node\versions\22.22.2-3\node.exe" server.js
pause
