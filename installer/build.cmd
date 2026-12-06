@echo off
rem 編譯安裝程式 installer\build\HorizonAgents-Setup.exe：
rem   1. launcher\build.cmd 編譯 Horizon.exe（和 HorizonSensors.exe，如果找得到 LibreHardwareMonitorLib.dll）；
rem   2. make_payload.ps1 把版本庫裏的檔案（git ls-files，不含 config.json、data\ 等私人資料）和編譯出的 exe 打包成 payload.zip；
rem   3. 用 Windows 自帶的 .NET Framework csc.exe 編譯 Setup.cs，把 payload.zip 嵌進去。
cd /d "%~dp0"
call ..\launcher\build.cmd || exit /b 1
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File make_payload.ps1 || exit /b 1
set CSC=%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe
if not exist "%CSC%" set CSC=%WINDIR%\Microsoft.NET\Framework\v4.0.30319\csc.exe
if not exist build mkdir build
"%CSC%" /nologo /codepage:65001 /target:winexe /optimize+ /out:build\HorizonAgents-Setup.exe /win32icon:..\launcher\horizon.ico /win32manifest:setup.manifest /resource:payload.zip,payload.zip /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.Management.dll /r:System.IO.Compression.dll /r:System.Web.Extensions.dll Setup.cs ..\launcher\AppIdentity.cs || exit /b 1
echo 已生成 %~dp0build\HorizonAgents-Setup.exe
