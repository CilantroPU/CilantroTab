@echo off
setlocal
rem ============================================================================
rem CilantroTab build script for Windows.
rem NOTE: This file is intentionally ASCII-only. cmd.exe misparses UTF-8 batch
rem files that contain CJK characters (it resumes reading mid-line, which can
rem execute fragments of comment lines). Keep it ASCII.
rem Python handling: uses a system Python if one is found; otherwise tries
rem winget; otherwise bootstraps a portable Python 3.12.10 from python.org
rem into build\cache (no system install needed).
rem Outputs:
rem   build\release\CilantroTab-Setup.exe    installer (needs Inno Setup 6)
rem   build\release\CilantroTab-portable.zip portable version
rem ============================================================================
set "BUILD=%~dp0"
if "%BUILD:~-1%"=="\" set "BUILD=%BUILD:~0,-1%"
for %%I in ("%BUILD%\..") do set "ROOT=%%~fI"
set "LOG=%BUILD%\build.log"
echo ==== CilantroTab build %DATE% %TIME% ==== > "%LOG%"
echo Project root: %ROOT%
echo Log file: %LOG%

set "CACHE=%BUILD%\cache"
set "BINOUT=%BUILD%\bin"
if not exist "%CACHE%" mkdir "%CACHE%"
if not exist "%BINOUT%" mkdir "%BINOUT%"
if not exist "%BUILD%\release" mkdir "%BUILD%\release"

rem ================= Python =================
call :find_py
if defined PY goto :use_system
echo No usable Python found. Trying automatic setup ...

where winget >nul 2>&1
if errorlevel 1 goto :installer
echo Installing Python 3.12 via winget, user scope ...
winget install -e --id Python.Python.3.12 --scope user --accept-source-agreements --accept-package-agreements >>"%LOG%" 2>&1
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if defined PY goto :use_system

:installer
rem The portable embeddable Python has NO tkinter, so a GUI build needs the
rem full installer. Silent per-user install from python.org, with Tcl/Tk.
set "PYINST=%CACHE%\python-3.12.10-amd64.exe"
if not exist "%PYINST%" (
  echo Downloading Python 3.12.10 installer from python.org ...
  curl -L --fail -o "%PYINST%" "https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe" >>"%LOG%" 2>&1
  if errorlevel 1 goto :embed
)
echo Installing Python 3.12.10 silently (per-user, with Tcl/Tk for the GUI) ...
"%PYINST%" /quiet InstallAllUsers=0 PrependPath=1 Include_pip=1 Include_tcltk=1 >>"%LOG%" 2>&1
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if defined PY goto :use_system

:embed
set "PYEMB=%CACHE%\pyembed"
set "EMB_ZIP=python-3.12.10-embed-amd64.zip"
set "EMB_URL=https://www.python.org/ftp/python/3.12.10/%EMB_ZIP%"
if not exist "%PYEMB%\python.exe" (
  if not exist "%CACHE%\%EMB_ZIP%" (
    echo Downloading portable Python 3.12.10 from python.org ...
    curl -L --fail -o "%CACHE%\%EMB_ZIP%" "%EMB_URL%" >>"%LOG%" 2>&1
    if errorlevel 1 (
      echo [ERROR] Portable Python download failed. Check network, or install
      echo Python 3.11+ manually from python.org with "Add python.exe to PATH".
      goto :fail
    )
  )
  echo Extracting portable Python ...
  powershell -NoProfile -Command "Expand-Archive -Force '%CACHE%\%EMB_ZIP%' '%PYEMB%'" >>"%LOG%" 2>&1
)
if not exist "%PYEMB%\python.exe" (
  echo [ERROR] Portable Python extract failed. See build.log.
  goto :fail
)
rem Enable site-packages in the embeddable Python
> "%PYEMB%\python312._pth" echo python312.zip
>>"%PYEMB%\python312._pth" echo .
>>"%PYEMB%\python312._pth" echo Lib\site-packages
>>"%PYEMB%\python312._pth" echo import site
if not exist "%CACHE%\get-pip.py" (
  curl -L --fail -o "%CACHE%\get-pip.py" "https://bootstrap.pypa.io/get-pip.py" >>"%LOG%" 2>&1
  if errorlevel 1 (
    echo [ERROR] get-pip.py download failed. Check network and retry.
    goto :fail
  )
)
"%PYEMB%\python.exe" "%CACHE%\get-pip.py" --no-warn-script-location >>"%LOG%" 2>&1
if errorlevel 1 (
  echo [ERROR] pip bootstrap failed. See build.log.
  goto :fail
)
set "PATH=%PYEMB%;%PYEMB%\Scripts;%PATH%"
echo Using portable Python in build\cache\pyembed
python --version
goto :env_ready

:use_system
echo Using Python: %PY%
%PY% --version >>"%LOG%" 2>&1
%PY% --version
if not exist "%BUILD%\.venv-build" (
  echo Creating build virtualenv ...
  %PY% -m venv "%BUILD%\.venv-build" >>"%LOG%" 2>&1
  if errorlevel 1 (
    echo [ERROR] venv creation failed. See build.log.
    goto :fail
  )
)
call "%BUILD%\.venv-build\Scripts\activate.bat"

:env_ready
python -m pip install --quiet --upgrade pip pyinstaller pywebview >>"%LOG%" 2>&1
if errorlevel 1 (
  echo [ERROR] pip install of PyInstaller failed, usually a network issue. See build.log.
  goto :fail
)

:step3
python -c "import tkinter" >>"%LOG%" 2>&1
if errorlevel 1 echo [WARN] tkinter not importable in the build Python - the GUI will fall back to the web console. See build.log.
echo [1/3] Building CilantroTab.exe with PyInstaller ...
pushd "%ROOT%\app"
python -m PyInstaller --noconfirm --clean --onedir --windowed --collect-all webview --collect-all pythonnet --collect-all clr_loader --name CilantroTab --icon "%ROOT%\assets\icon.ico" --distpath "%BUILD%\dist" --workpath "%BUILD%\pyi-work" --specpath "%BUILD%" --add-data "%ROOT%\app\cilantrotab\web;cilantrotab\web" --add-data "%ROOT%\app\cilantrotab\kernel.json;cilantrotab" --add-data "%ROOT%\app\cilantrotab\persona_catalog.json;cilantrotab" --add-data "%ROOT%\app\cilantrotab\ebwebview-seed.zip;cilantrotab" --add-data "%ROOT%\app\cilantrotab\splash-icon.png;cilantrotab" main.py >>"%LOG%" 2>&1
set "PYI_ERR=%ERRORLEVEL%"
popd
if not "%PYI_ERR%"=="0" (
  echo [ERROR] PyInstaller failed. See the end of build.log.
  goto :fail
)
if not exist "%BUILD%\dist\CilantroTab\CilantroTab.exe" (
  echo [ERROR] CilantroTab.exe not produced. See build.log.
  goto :fail
)

echo [2/3] Assembling portable zip ...
set "PORTABLE=%BUILD%\release\CilantroTab-portable"
rem Refresh only the program parts (exe + _internal). The data folder
rem (envs, kernels, sing-box, EBWebView store) is kept exactly as-is,
rem so a rebuild never wipes user data; it is created empty if missing.
if not exist "%PORTABLE%" mkdir "%PORTABLE%"
if exist "%PORTABLE%\CilantroTab.exe" del /f /q "%PORTABLE%\CilantroTab.exe" 2>nul
if exist "%PORTABLE%\CilantroTab.exe" (
  echo [ERROR] The old CilantroTab.exe in build\release is locked - CilantroTab is still running.
  echo End CilantroTab.exe in Task Manager first, then re-run this script.
  goto :fail
)
if exist "%PORTABLE%\_internal" rmdir /s /q "%PORTABLE%\_internal"
xcopy /e /i /y /q "%BUILD%\dist\CilantroTab\*" "%PORTABLE%\" >>"%LOG%" 2>&1
if errorlevel 1 (
  echo [ERROR] Failed to copy the new CilantroTab.exe. Close CilantroTab and re-run.
  goto :fail
)
echo portable> "%PORTABLE%\portable.txt"
copy /y "%BUILD%\*.txt" "%PORTABLE%\" >>"%LOG%" 2>&1
if not exist "%PORTABLE%\data" mkdir "%PORTABLE%\data"
rem Seed data from the master copy on this drive, so a build in a fresh
rem tree still ships a ready data folder incl. the EBWebView store.
rem Only when the portable data has no EBWebView yet; existing data wins.
set "MASTER=%BUILD:~0,2%\CilantroTabData"
if not exist "%PORTABLE%\data\webview\EBWebView" if not exist "%PORTABLE%\data\EBWebView" (
  if exist "%MASTER%\webview\EBWebView" xcopy /e /i /y /q "%MASTER%\*" "%PORTABLE%\data\" >>"%LOG%" 2>&1
  if exist "%MASTER%\EBWebView" xcopy /e /i /y /q "%MASTER%\*" "%PORTABLE%\data\" >>"%LOG%" 2>&1
)
rem Place the bundled EBWebView seed into data, so the shipped package
rem already contains data\webview\EBWebView before the first launch.
if not exist "%PORTABLE%\data\webview\EBWebView" if exist "%ROOT%\app\cilantrotab\ebwebview-seed.zip" (
  powershell -NoProfile -Command "Expand-Archive -Force -LiteralPath '%ROOT%\app\cilantrotab\ebwebview-seed.zip' -DestinationPath '%PORTABLE%\data\webview'" >>"%LOG%" 2>&1
)
rem Zip everything side by side: CilantroTab.exe, _internal and data.
powershell -NoProfile -Command "Compress-Archive -Force -Path '%PORTABLE%\*' -DestinationPath '%BUILD%\release\CilantroTab-portable.zip'" >>"%LOG%" 2>&1
echo Portable zip done: build\release\CilantroTab-portable.zip

echo [3/3] Installer ...
set "ISCC="
if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if not defined ISCC goto :no_iscc
"%ISCC%" "%BUILD%\installer.iss" >>"%LOG%" 2>&1
if errorlevel 1 (
  echo [ERROR] Inno Setup compile failed. See build.log.
  goto :fail
)
echo Installer done: build\release\CilantroTab-Setup.exe
goto :done
:no_iscc
echo Inno Setup 6 not found, installer skipped. The portable zip is ready to use.
echo Install Inno Setup 6 and re-run this script if you also want the installer.

:done
echo.
echo ==== BUILD OK ====
pause
exit /b 0

:fail
echo.
echo Build stopped. Send build\build.log to your assistant to see which step failed.
pause
exit /b 1

:find_py
set "PY="
where py >nul 2>&1 && py -3 --version >nul 2>&1 && set "PY=py -3"
if not defined PY where python >nul 2>&1 && python --version >nul 2>&1 && set "PY=python"
if not defined PY for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do if exist "%%D\python.exe" set "PY=%%D\python.exe"
if not defined PY for /d %%D in ("%ProgramFiles%\Python3*") do if exist "%%D\python.exe" set "PY=%%D\python.exe"
exit /b 0
