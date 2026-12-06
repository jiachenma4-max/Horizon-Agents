@echo off
rem 編譯 Horizon.exe（啟動器）和 HorizonSensors.exe（以管理員權限讀溫度），
rem 用 Windows 自帶的 .NET Framework 編譯器，不需要安裝任何東西。
rem HorizonSensors 需要 LibreHardwareMonitorLib.dll：設定 LHM_DIR，或放在 ..\runtime\LibreHardwareMonitor*、..\..\LibreHardwareMonitor*。
cd /d "%~dp0"
set CSC=%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe
if not exist "%CSC%" set CSC=%WINDIR%\Microsoft.NET\Framework\v4.0.30319\csc.exe
"%CSC%" /nologo /codepage:65001 /target:winexe /optimize+ /out:..\Horizon.exe /win32icon:horizon.ico /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.Management.dll Horizon.cs AppIdentity.cs || exit /b 1
if not defined LHM_DIR for /d %%d in ("..\runtime\LibreHardwareMonitor*" "..\..\LibreHardwareMonitor*") do if exist "%%~fd\LibreHardwareMonitorLib.dll" set "LHM_DIR=%%~fd"
if not defined LHM_DIR (
  echo 找不到 LibreHardwareMonitorLib.dll，跳過 HorizonSensors.exe（溫度守護只會讀到 NVIDIA GPU 溫度）
  exit /b 0
)
"%CSC%" /nologo /codepage:65001 /target:winexe /optimize+ /out:HorizonSensors.exe /win32icon:horizon.ico /win32manifest:sensors.manifest /r:"%LHM_DIR%\LibreHardwareMonitorLib.dll" HorizonSensors.cs || exit /b 1
