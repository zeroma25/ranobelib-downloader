#!/usr/bin/env bash
# ============================================================
# RanobeLIB Downloader - Скрипт быстрого запуска для Linux и macOS
# ============================================================

set -e

export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR" || exit 1

RUN_MODE="gui"
case "${1-}" in
    cli|--cli) RUN_MODE="cli"; shift ;;
    gui|--gui) shift ;;
esac
REQUIREMENTS_FILE="requirements.txt"
PACKAGE_FILES=("requirements.txt")
if [ "$RUN_MODE" = "gui" ]; then
    REQUIREMENTS_FILE="requirements-gui.txt"
    PACKAGE_FILES+=("$REQUIREMENTS_FILE")
fi

if [ -t 1 ]; then
    RED='\033[0;31m'
    GREEN='\033[0;32m'
    YELLOW='\033[1;33m'
    BLUE='\033[0;34m'
    CYAN='\033[0;36m'
    BOLD='\033[1m'
    NC='\033[0m'
else
    RED=''
    GREEN=''
    YELLOW=''
    BLUE=''
    CYAN=''
    BOLD=''
    NC=''
fi

pause_on_error() {
    if [ -t 0 ]; then
        echo ""
        read -r -p "Нажмите Enter для выхода..." dummy
    fi
}

check_packages() {
    "$VENV_PY" -c "import importlib.metadata as m, re, sys; [m.version(x[0]) for path in sys.argv[1:] for s in open(path, encoding='utf-8-sig') if (x := re.match(r'[A-Za-z0-9][A-Za-z0-9._-]*', s.strip()))]" "${PACKAGE_FILES[@]}"
}

write_cache() {
    if [ -d "$CLI_FLAG" ]; then return 1; fi
    if [ "$RUN_MODE" = "gui" ] && { [ -d "$GUI_CORE_FLAG" ] || [ -d "$GUI_FLAG" ]; }; then return 1; fi
    cp requirements.txt "$CLI_FLAG" || return 1
    if [ "$RUN_MODE" = "gui" ]; then
        cp requirements.txt "$GUI_CORE_FLAG" || return 1
        cp requirements-gui.txt "$GUI_FLAG" || return 1
    fi
}

echo -e "${CYAN}============================================================${NC}"
echo -e "${BOLD}          RanobeLIB Downloader - Быстрый запуск            ${NC}"
echo -e "${CYAN}============================================================${NC}"
echo -e " Режим запуска      : $RUN_MODE"
echo -e " Консольный режим   : ./run_cli.sh"
echo -e " Графический режим  : ./run_gui.sh"
echo -e "${CYAN}============================================================${NC}"
echo ""

# -----------------------------------------------------------
# 0. Проверка наличия ключевых файлов проекта
# -----------------------------------------------------------
for required_file in "main.py" "requirements.txt" "$REQUIREMENTS_FILE"; do
    if [ ! -f "$required_file" ]; then
        echo -e "${RED}============================================================${NC}"
        echo -e "${RED}[ОШИБКА] Файл $required_file не найден!${NC}"
        echo "Убедитесь, что запускаете скрипт из корневой папки проекта."
        echo -e "${RED}============================================================${NC}"
        pause_on_error
        exit 1
    fi
done

# -----------------------------------------------------------
# 1. Проверка .venv и поиск Python >= 3.10 для создания окружения
# -----------------------------------------------------------
echo -e "${GREEN}[1/4]${NC} Проверка Python..."

VENV_DIR=".venv"
VENV_PY="$VENV_DIR/bin/python"
CLI_FLAG="$VENV_DIR/installed-cli.flag"
GUI_CORE_FLAG="$VENV_DIR/installed-gui-core.flag"
GUI_FLAG="$VENV_DIR/installed-gui.flag"
NEED_INSTALL=0

PYTHON_EXE=""
if [ -f "$VENV_PY" ] && "$VENV_PY" -c "import sys, pip; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >/dev/null 2>&1; then
    PYTHON_EXE="$VENV_PY"
fi

if [ -z "$PYTHON_EXE" ]; then
    PYTHON_CANDIDATES=(python3 python)
    while IFS= read -r cmd; do
        PYTHON_CANDIDATES+=("$cmd")
    done < <(
        compgen -c python3. |
            grep -Ex 'python3\.[0-9]+' |
            LC_ALL=C sort -t. -k2,2nr -u
    )

    for cmd in "${PYTHON_CANDIDATES[@]}"; do
        if command -v "$cmd" >/dev/null 2>&1; then
            if "$cmd" -c "import sys, venv, ensurepip; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >/dev/null 2>&1; then
                PYTHON_EXE="$cmd"
                break
            fi
        fi
    done
fi

if [ -z "$PYTHON_EXE" ]; then
    echo ""
    echo -e "${RED}============================================================${NC}"

    OLD_PYTHON=""
    for cmd in "${PYTHON_CANDIDATES[@]}"; do
        if command -v "$cmd" >/dev/null 2>&1; then
            OLD_PYTHON="$cmd"
            break
        fi
    done

    if [ -n "$OLD_PYTHON" ]; then
        CURRENT_VER=$("$OLD_PYTHON" --version 2>&1 || true)
        echo -e "${RED}[ОШИБКА] Обнаружена неподходящая версия Python или отсутствует venv/ensurepip!${NC}"
        echo -e "Текущая версия: ${BOLD}$CURRENT_VER${NC}"
        echo -e "Для работы программы требуется Python 3.10 или выше с установленным модулем venv."
    else
        echo -e "${RED}[ОШИБКА] Python не обнаружен в вашей системе!${NC}"
        echo -e "Для работы программы необходимо установить Python 3.10 или выше."
    fi

    echo ""
    echo "Рекомендации по установке Python:"
    OS_NAME="$(uname -s)"
    if [ "$OS_NAME" = "Darwin" ]; then
        echo "  • macOS (Homebrew): brew install python"
        echo "  • или скачайте установщик: https://www.python.org/downloads/"
    elif [ -f /etc/debian_version ]; then
        echo "  • Ubuntu/Debian: sudo apt update && sudo apt install python3 python3-venv python3-pip"
    elif [ -f /etc/arch-release ]; then
        echo "  • Arch Linux: sudo pacman -S python python-pip"
    elif [ -f /etc/fedora-release ]; then
        echo "  • Fedora: sudo dnf install python3 python3-pip"
    else
        echo "  • Установите Python 3.10+ через менеджер пакетов вашей ОС"
        echo "  • или с официального сайта: https://www.python.org/downloads/"
    fi
    echo -e "${RED}============================================================${NC}"
    pause_on_error
    exit 1
fi

PYTHON_VER=$("$PYTHON_EXE" --version 2>&1)
echo -e "${GREEN}[OK]${NC} Найден: ${BOLD}$PYTHON_VER${NC} ($PYTHON_EXE)"
echo ""

# -----------------------------------------------------------
# 2. Настройка виртуального окружения (.venv)
# -----------------------------------------------------------
if [ "$PYTHON_EXE" != "$VENV_PY" ]; then
    echo -e "${GREEN}[2/4]${NC} Создание виртуального окружения (.venv)..."
    echo "      При первом запуске или восстановлении окружения, пожалуйста, подождите..."
    if ! "$PYTHON_EXE" -m venv --clear "$VENV_DIR"; then
        rm -rf "$VENV_DIR"
        echo ""
        echo -e "${RED}============================================================${NC}"
        echo -e "${RED}[ОШИБКА] Не удалось создать виртуальное окружение!${NC}"
        if [ -f /etc/debian_version ]; then
            echo -e "${YELLOW}Подсказка для Ubuntu/Debian:${NC} пакет venv может отсутствовать."
            echo "Выполните команду: sudo apt install python3-venv"
        fi
        echo -e "${RED}============================================================${NC}"
        pause_on_error
        exit 1
    fi
    echo -e "${GREEN}[OK]${NC} Виртуальное окружение успешно создано."
    NEED_INSTALL=1
else
    echo -e "${GREEN}[2/4]${NC} Виртуальное окружение готово (.venv)."
fi
echo ""

# -----------------------------------------------------------
# 3. Проверка и установка зависимостей
# -----------------------------------------------------------
if [ "$NEED_INSTALL" -eq 0 ]; then
    if [ "$RUN_MODE" = "cli" ]; then
        cmp -s requirements.txt "$CLI_FLAG" || NEED_INSTALL=1
    else
        cmp -s requirements.txt "$GUI_CORE_FLAG" || NEED_INSTALL=1
        cmp -s requirements-gui.txt "$GUI_FLAG" || NEED_INSTALL=1
    fi
fi
if [ "$NEED_INSTALL" -eq 0 ] && ! check_packages >/dev/null 2>&1; then
    NEED_INSTALL=1
fi
if [ "$NEED_INSTALL" -eq 0 ] && ! "$VENV_PY" -m pip check >/dev/null 2>&1; then
    echo -e "${YELLOW}[ВНИМАНИЕ]${NC} Обнаружены отсутствующие или несовместимые зависимости."
    NEED_INSTALL=1
fi

if [ "$NEED_INSTALL" -eq 1 ]; then
    echo -e "${GREEN}[3/4]${NC} Установка необходимых библиотек ($REQUIREMENTS_FILE)..."
    echo "      Это займет некоторое время при первом запуске..."
    echo ""
    "$VENV_PY" -m pip install --upgrade pip >/dev/null 2>&1 || true
    if ! "$VENV_PY" -m pip install -r "$REQUIREMENTS_FILE"; then
        echo ""
        echo -e "${RED}============================================================${NC}"
        echo -e "${RED}[ОШИБКА] Сбой при установке библиотек!${NC}"
        echo "Пожалуйста, проверьте подключение к интернету и повторите запуск."
        echo -e "${RED}============================================================${NC}"
        pause_on_error
        exit 1
    fi
    if ! "$VENV_PY" -m pip check; then
        echo ""
        echo -e "${RED}============================================================${NC}"
        echo -e "${RED}[ОШИБКА] Проверка зависимостей после установки не пройдена!${NC}"
        echo "Ознакомьтесь с сообщениями pip check выше."
        echo -e "${RED}============================================================${NC}"
        pause_on_error
        exit 1
    fi
    if ! check_packages; then
        echo -e "${RED}[ОШИБКА] Не удалось подтвердить готовность профиля $RUN_MODE.${NC}"
        pause_on_error
        exit 1
    fi
    if ! write_cache; then
        echo -e "${RED}[ОШИБКА] Не удалось сохранить кеш профиля $RUN_MODE.${NC}"
        pause_on_error
        exit 1
    fi
    echo ""
    echo -e "${GREEN}[OK]${NC} Все библиотеки успешно установлены."
else
    echo -e "${GREEN}[3/4]${NC} Все библиотеки уже установлены и готовы к работе."
fi
echo ""

if [ "${1-}" = "--check-env" ]; then
    echo -e "${GREEN}[OK]${NC} Проверка окружения выполнена успешно."
    exit 0
fi

# -----------------------------------------------------------
# 4. Запуск программы
# -----------------------------------------------------------
echo -e "${GREEN}[4/4]${NC} Запуск RanobeLIB Downloader..."
echo ""

set +e

if [ "$RUN_MODE" = "cli" ] && [ -t 1 ] && [ "${TERM:-dumb}" != "dumb" ]; then
    printf '\033[2J\033[H'
fi

PYTHONPYCACHEPREFIX="$SCRIPT_DIR/$VENV_DIR/pycache" "$VENV_PY" main.py "$RUN_MODE" "$@"

APP_EXIT_CODE=$?

if [ $APP_EXIT_CODE -ne 0 ] && [ $APP_EXIT_CODE -ne 129 ] && [ $APP_EXIT_CODE -ne 130 ] && [ $APP_EXIT_CODE -ne 143 ] && [ "$RUN_MODE" != "cli" ]; then
    echo ""
    echo -e "${YELLOW}============================================================${NC}"
    echo -e "${YELLOW}[ИНФОРМАЦИЯ] Программа завершила работу с кодом: $APP_EXIT_CODE${NC}"
    echo -e "${YELLOW}Если произошла ошибка, ознакомьтесь с сообщением выше.${NC}"
    echo -e "${YELLOW}============================================================${NC}"
    pause_on_error
fi

exit $APP_EXIT_CODE
