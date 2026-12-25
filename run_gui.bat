@echo off
chcp 65001 >nul
setlocal DisableDelayedExpansion

pushd "%~dp0" >nul 2>&1
if errorlevel 1 (
    echo [ОШИБКА] Не удалось открыть папку с программой.
    pause
    exit /b 1
)

set "APP_EXIT_CODE=1"

set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

set "RUN_MODE=gui"
if /i "%~1"=="cli" set "RUN_MODE=cli"
if /i "%~1"=="--cli" set "RUN_MODE=cli"
set "REQUIREMENTS_FILE=requirements.txt"
set "PACKAGE_FILES=requirements.txt"
if "%RUN_MODE%"=="gui" (
    set "REQUIREMENTS_FILE=requirements-gui.txt"
    set "PACKAGE_FILES=requirements.txt requirements-gui.txt"
)

title RanobeLIB Downloader

echo ============================================================
echo           RanobeLIB Downloader - Быстрый запуск
echo ============================================================
echo  Режим запуска      : %RUN_MODE%
echo  Консольный режим   : run_cli.bat
echo  Графический режим  : run_gui.bat
echo ============================================================
echo.

:: -----------------------------------------------------------
:: 0. Проверка наличия ключевых файлов проекта
:: -----------------------------------------------------------
for %%F in ("main.py" "requirements.txt" "%REQUIREMENTS_FILE%") do (
    if exist "%%~F\" (
        echo [ОШИБКА] Вместо файла %%~F обнаружен каталог!
        pause
        goto :finish
    )
    if not exist "%%~F" (
        echo ============================================================
        echo [ОШИБКА] Файл %%~F не найден!
        echo Убедитесь, что запускаете скрипт из папки с программой.
        echo ============================================================
        echo.
        pause
        goto :finish
    )
)

:: -----------------------------------------------------------
:: 1. Проверка .venv и поиск Python >= 3.10 для создания окружения
:: -----------------------------------------------------------
echo [1/4] Проверка Python...

set "VENV_DIR=.venv"
set "VENV_PY=%VENV_DIR%\Scripts\python.exe"
set "CLI_FLAG=%VENV_DIR%\installed-cli.flag"
set "GUI_CORE_FLAG=%VENV_DIR%\installed-gui-core.flag"
set "GUI_FLAG=%VENV_DIR%\installed-gui.flag"
set "NEED_INSTALL=0"

set "PYTHON_EXE="
if exist "%VENV_PY%" (
    "%VENV_PY%" -c "import sys, pip; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1 && set "PYTHON_EXE=%VENV_PY%"
)

if defined PYTHON_EXE goto :python_ok

for %%C in ("py -3" "python" "py" "python3") do (
    if not defined PYTHON_EXE (
        %%~C -c "import sys, venv, ensurepip; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1 && set "PYTHON_EXE=%%~C"
    )
)

if defined PYTHON_EXE goto :python_ok

set "OLD_PYTHON="
for %%C in ("py -3" "python" "py" "python3") do (
    if not defined OLD_PYTHON (
        %%~C -c "import sys" >nul 2>&1 && set "OLD_PYTHON=%%~C"
    )
)

echo.
echo ============================================================
if defined OLD_PYTHON (
    echo [ОШИБКА] Обнаружена неподходящая версия Python или отсутствует venv/ensurepip!
    for /f "tokens=*" %%V in ('%OLD_PYTHON% --version 2^>^&1') do echo Ваша версия: %%V
    echo.
    echo Для работы программы требуется Python 3.10 или выше с поддержкой venv.
    echo Пожалуйста, установите официальную версию с сайта:
    echo https://www.python.org/downloads/
) else (
    echo [ОШИБКА] Python не обнаружен в вашей системе!
    echo.
    echo Для работы программы необходимо установить Python 3.10 или выше.
    echo.
    echo Инструкция по установке:
    echo 1. Скачайте установщик с сайта: https://www.python.org/downloads/
    echo 2. Запустите установку ^(рекомендуется Python 3.12^).
    echo 3. ВАЖНО: В первом окне установщика обязательно отметьте галочку:
    echo    [x] "Add Python to PATH" ^(Добавить Python в переменные среды PATH^)
    echo.
    echo Быстрая установка через консоль Windows 10/11:
    echo    winget install Python.Python.3.12
    echo.
    echo 4. После завершения установки перезапустите этот файл.
)
echo ============================================================
echo.
pause
goto :finish

:python_ok
for /f "tokens=*" %%V in ('%PYTHON_EXE% --version 2^>^&1') do set "PYTHON_VER=%%V"
echo [OK] Найден: %PYTHON_VER% (%PYTHON_EXE%)
echo.

:: -----------------------------------------------------------
:: 2. Настройка виртуального окружения (.venv)
:: -----------------------------------------------------------
if "%PYTHON_EXE%"=="%VENV_PY%" goto :venv_exists

:make_venv
echo [2/4] Создание виртуального окружения (.venv)...
echo       При первом запуске или восстановлении окружения, пожалуйста, подождите...
%PYTHON_EXE% -m venv --clear "%VENV_DIR%"
if errorlevel 1 (
    if exist "%VENV_DIR%" rmdir /s /q "%VENV_DIR%" >nul 2>&1
    echo.
    echo ============================================================
    echo [ОШИБКА] Не удалось создать виртуальное окружение!
    echo Проверьте права на запись в текущую папку.
    echo ============================================================
    echo.
    pause
    goto :finish
)
echo [OK] Виртуальное окружение успешно создано.
set "NEED_INSTALL=1"
goto :venv_done

:venv_exists
echo [2/4] Виртуальное окружение готово (.venv).

:venv_done
echo.

:: -----------------------------------------------------------
:: 3. Проверка и установка зависимостей
:: -----------------------------------------------------------
if "%NEED_INSTALL%"=="0" (
    if "%RUN_MODE%"=="cli" (
        fc /b "requirements.txt" "%CLI_FLAG%" >nul 2>&1 || set "NEED_INSTALL=1"
    ) else (
        fc /b "requirements.txt" "%GUI_CORE_FLAG%" >nul 2>&1 || set "NEED_INSTALL=1"
        fc /b "requirements-gui.txt" "%GUI_FLAG%" >nul 2>&1 || set "NEED_INSTALL=1"
    )
)

if "%NEED_INSTALL%"=="0" (
    call :check_packages >nul 2>&1 || set "NEED_INSTALL=1"
)

if "%NEED_INSTALL%"=="0" (
    "%VENV_PY%" -m pip check >nul 2>&1 || (
        echo [ВНИМАНИЕ] Обнаружены отсутствующие или несовместимые зависимости.
        set "NEED_INSTALL=1"
    )
)

if "%NEED_INSTALL%"=="0" goto :dependencies_ok

echo [3/4] Установка необходимых библиотек (%REQUIREMENTS_FILE%)...
echo       Это может занять некоторое время при первом запуске...
echo.
"%VENV_PY%" -m pip install --upgrade pip >nul 2>&1
"%VENV_PY%" -m pip install -r "%REQUIREMENTS_FILE%"
if errorlevel 1 (
    echo.
    echo ============================================================
    echo [ОШИБКА] Сбой при установке библиотек!
    echo Пожалуйста, проверьте подключение к интернету и повторите запуск.
    echo ============================================================
    echo.
    pause
    goto :finish
)
"%VENV_PY%" -m pip check
if errorlevel 1 (
    echo.
    echo ============================================================
    echo [ОШИБКА] Проверка зависимостей после установки не пройдена!
    echo Ознакомьтесь с сообщениями pip check выше.
    echo ============================================================
    echo.
    pause
    goto :finish
)
call :check_packages
if errorlevel 1 (
    echo [ОШИБКА] Не удалось подтвердить готовность профиля %RUN_MODE%.
    pause
    goto :finish
)

if exist "%CLI_FLAG%\" goto :cache_error
if "%RUN_MODE%"=="gui" (
    if exist "%GUI_CORE_FLAG%\" goto :cache_error
    if exist "%GUI_FLAG%\" goto :cache_error
)
copy /b /y "requirements.txt" "%CLI_FLAG%" >nul 2>&1
if errorlevel 1 goto :cache_error
if "%RUN_MODE%"=="gui" (
    copy /b /y "requirements.txt" "%GUI_CORE_FLAG%" >nul 2>&1
    if errorlevel 1 goto :cache_error
    copy /b /y "requirements-gui.txt" "%GUI_FLAG%" >nul 2>&1
    if errorlevel 1 goto :cache_error
)
echo.
echo [OK] Все библиотеки успешно установлены.
goto :dependencies_done

:cache_error
echo [ОШИБКА] Не удалось сохранить кеш профиля %RUN_MODE%.
pause
goto :finish

:dependencies_ok
echo [3/4] Все библиотеки уже установлены и готовы к работе.

:dependencies_done
echo.

if /i "%~1"=="--check-env" goto :environment_ready
if /i "%~2"=="--check-env" (
    if /i "%~1"=="cli" goto :environment_ready
    if /i "%~1"=="gui" goto :environment_ready
    if /i "%~1"=="--cli" goto :environment_ready
    if /i "%~1"=="--gui" goto :environment_ready
)
goto :launch

:environment_ready
echo [OK] Проверка окружения выполнена успешно.
set "APP_EXIT_CODE=0"
goto :finish

:: -----------------------------------------------------------
:: 4. Запуск программы
:: -----------------------------------------------------------
:launch
echo [4/4] Запуск RanobeLIB Downloader...
echo.

if "%RUN_MODE%"=="cli" (
    "%VENV_PY%" -c "import sys; sys.exit(0 if sys.stdout.isatty() else 1)" && cls
)

set "PYTHONPYCACHEPREFIX=%~dp0%VENV_DIR%\pycache"

if /i "%~1"=="cli" goto :launch_main
if /i "%~1"=="gui" goto :launch_main
if /i "%~1"=="--cli" goto :launch_main
if /i "%~1"=="--gui" goto :launch_main

"%VENV_PY%" main.py gui %*
goto :after_run

:launch_main
"%VENV_PY%" main.py %*
goto :after_run

:after_run
set "APP_EXIT_CODE=%ERRORLEVEL%"
if not "%APP_EXIT_CODE%"=="0" (
    if not "%RUN_MODE%"=="cli" (
        echo.
        echo ============================================================
        echo [ИНФОРМАЦИЯ] Программа завершила работу с кодом ошибки: %APP_EXIT_CODE%
        echo Если произошла ошибка, ознакомьтесь с сообщением выше.
        echo ============================================================
        echo.
        pause
    )
)

:finish
popd
exit /b %APP_EXIT_CODE%

:check_packages
"%VENV_PY%" -c "import importlib.metadata as m, re, sys; [m.version(x[0]) for path in sys.argv[1:] for s in open(path, encoding='utf-8-sig') if (x := re.match(r'[A-Za-z0-9][A-Za-z0-9._-]*', s.strip()))]" %PACKAGE_FILES%
exit /b %ERRORLEVEL%
