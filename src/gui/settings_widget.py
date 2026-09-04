"""
Виджет с настройками для выбора формата скачивания и пути сохранения
"""

from typing import Any, Dict, List

from PyQt6.QtCore import pyqtSignal, QTimer, Qt
from PyQt6.QtGui import QFontMetrics
from PyQt6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..cache import ChapterCache
from ..creators import CREATORS
from ..settings import settings, prepare_save_directory, SaveDirectoryResult
from .resources import SVG_CLEAR_CACHE, SVG_DOWNLOAD, get_svg_icon
from .utils import ask_confirmation, show_info_message, show_warning_message
from .widgets import create_horizontal_separator, create_icon_button


MAX_MENU_NOVEL_NAME_WIDTH = 320


class SettingsWidget(QWidget):
    """Виджет с настройками для скачивания"""

    settings_changed = pyqtSignal()
    cache_cleared = pyqtSignal()

    def __init__(self, cache: ChapterCache):
        super().__init__()
        self.cache = cache
        self.format_checkboxes = {}
        self.option_checkboxes = {}
        self.current_novel_id = None
        
        self._pending_updates = {}
        self._loading = False
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(1000)
        self._save_timer.timeout.connect(self._commit_settings)
        
        self._setup_ui()
        self._load_settings()
        self._connect_signals()

    def set_current_novel_id(self, novel_id: str):
        self.current_novel_id = novel_id

    def _setup_ui(self):
        """Настройка интерфейса виджета"""
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)

        settings_title_label = QLabel("Настройки")
        font = settings_title_label.font()
        font.setBold(True)
        settings_title_label.setFont(font)
        main_layout.addWidget(settings_title_label)

        content_frame = QFrame()
        content_frame.setObjectName("contentFrame")
        settings_layout = QVBoxLayout(content_frame)

        cache_layout = QHBoxLayout()
        cache_layout.setContentsMargins(0, 0, 0, 0)
        
        self.option_checkboxes["cache_chapters"] = QCheckBox("Использовать локальный кэш")
        self.option_checkboxes["cache_chapters"].setToolTip(
            "Сохранять главы на устройстве и использовать их при повторных запросах"
        )
        cache_layout.addWidget(self.option_checkboxes["cache_chapters"])
        
        cache_layout.addStretch()

        self.clear_cache_button = create_icon_button(
            get_svg_icon(SVG_CLEAR_CACHE),
            "Очистка кэша",
            size=20,
            icon_size=16,
        )
        self.clear_cache_button.setStyleSheet(
            "QPushButton { background-color: #d44637; } QPushButton:hover { background-color: #e74c3c; }"
        )
        
        cache_layout.addWidget(self.clear_cache_button)
        settings_layout.addLayout(cache_layout)
        settings_layout.addSpacing(5)
        
        self.clear_cache_button.clicked.connect(self._show_clear_cache_menu)

        separator = create_horizontal_separator()
        settings_layout.addWidget(separator)
        settings_layout.addSpacing(5)

        self.option_checkboxes["download_cover"] = QCheckBox("Скачивать обложку")
        self.option_checkboxes["download_cover"].setToolTip("Включает скачивание обложки новеллы")
        settings_layout.addWidget(self.option_checkboxes["download_cover"])

        self.option_checkboxes["download_images"] = QCheckBox("Скачивать изображения из глав")
        self.option_checkboxes["download_images"].setToolTip(
            "Включает скачивание изображений из глав"
        )
        settings_layout.addWidget(self.option_checkboxes["download_images"])

        self.option_checkboxes["compress_images"] = QCheckBox("Сжимать изображения")
        self.option_checkboxes["compress_images"].setToolTip(
            "Ограничение высоты/ширины изображений до 800px"
        )
        settings_layout.addWidget(self.option_checkboxes["compress_images"])

        self.option_checkboxes["add_translator"] = QCheckBox("Добавлять данные о переводчике")
        self.option_checkboxes["add_translator"].setToolTip(
            "Добавляет строку с переводчиком после названия главы"
        )
        settings_layout.addWidget(self.option_checkboxes["add_translator"])

        self.option_checkboxes["group_by_volumes"] = QCheckBox("Группировать главы по томам")
        self.option_checkboxes["group_by_volumes"].setToolTip(
            "Группировка по томам вместо указания тома в названии главы"
        )
        settings_layout.addWidget(self.option_checkboxes["group_by_volumes"])

        settings_layout.setSpacing(3)
        formats_label = QLabel("Формат книги:")
        formats_label.setStyleSheet("margin-top: 5px;")
        settings_layout.addWidget(formats_label)

        formats_layout = QGridLayout()
        formats_layout.setSpacing(5)

        for i, (format_name, creator_cls) in enumerate(CREATORS.items()):
            checkbox = QCheckBox(format_name)
            checkbox.setToolTip(creator_cls.description or format_name)

            row = i // 4
            col = i % 4
            formats_layout.addWidget(checkbox, row, col)

            self.format_checkboxes[format_name] = checkbox

        settings_layout.addLayout(formats_layout)

        path_label = QLabel("Каталог для сохранения:")
        path_label.setStyleSheet("margin-top: 5px;")
        settings_layout.addWidget(path_label)

        path_layout = QHBoxLayout()
        self.path_edit = QLineEdit()
        self.path_edit.setMinimumHeight(28)
        self.path_edit.setText("downloads")
        self.path_edit.setReadOnly(True)
        path_layout.addWidget(self.path_edit)

        self.browse_button = QPushButton("...")
        self.browse_button.setFixedWidth(30)
        self.browse_button.setMinimumHeight(28)
        self.browse_button.setToolTip("Выбрать каталог")
        self.browse_button.clicked.connect(self._browse_directory)
        path_layout.addWidget(self.browse_button)

        settings_layout.addLayout(path_layout)
        settings_layout.addStretch()
        main_layout.addWidget(content_frame)

        self.download_button = QPushButton(" Скачать")
        self.download_button.setMinimumHeight(40)
        self.download_button.setObjectName("downloadButton")
        self.download_button.setIcon(get_svg_icon(SVG_DOWNLOAD))

        main_layout.addWidget(self.download_button)

    def _load_settings(self):
        """Загрузка настроек из модуля settings"""
        self._loading = True
        try:
            for key, checkbox in self.option_checkboxes.items():
                checkbox.setChecked(settings.get(key))

            self.path_edit.setText(settings.get("save_directory"))

            selected_formats = settings.get("selected_formats")
            for format_name, checkbox in self.format_checkboxes.items():
                checkbox.setChecked(format_name in selected_formats)
        finally:
            self._loading = False

    def _connect_signals(self):
        """Подключение сигналов к слотам"""
        for key, checkbox in self.option_checkboxes.items():
            checkbox.stateChanged.connect(lambda state, k=key: self._save_option(k, bool(state)))

        for checkbox in self.format_checkboxes.values():
            checkbox.stateChanged.connect(self._save_formats)

    def _save_option(self, key: str, value: Any):
        """Сохранение отдельной настройки"""
        if self._loading:
            return
        settings.update(key, value)
        self._pending_updates[key] = value
        self._save_timer.start()

    def _save_formats(self):
        """Сохранение выбранных форматов"""
        if self._loading:
            return
        selected = self.get_selected_formats()
        settings.update("selected_formats", selected)
        self._pending_updates["selected_formats"] = selected
        self._save_timer.start()

    def flush_pending_settings(self) -> None:
        """Принудительное сохранение настроек (например, при закрытии)"""
        if self._save_timer.isActive():
            self._save_timer.stop()
        self._commit_settings()

    def _commit_settings(self):
        """Фактическая запись накопленных изменений на диск."""
        if self._pending_updates:
            if settings.save():
                self._pending_updates.clear()
                self.settings_changed.emit()

    def _apply_save_directory(self, directory: str) -> SaveDirectoryResult:
        """Проверяет и применяет каталог для сохранения."""
        result = prepare_save_directory(directory)
        if result.ok and result.path is not None:
            self.path_edit.setText(result.path)
            self._save_option("save_directory", result.path)
        return result

    def _browse_directory(self):
        """Открытие диалога выбора каталога."""
        dir_path = QFileDialog.getExistingDirectory(
            self,
            "Выберите каталог для сохранения",
            self.path_edit.text(),
            QFileDialog.Option.ShowDirsOnly,
        )

        if not dir_path:
            return

        result = self._apply_save_directory(dir_path)
        if not result.ok:
            show_warning_message(
                self,
                "Ошибка каталога",
                result.error or "Неизвестная ошибка.",
            )

    def _create_clear_cache_menu(self) -> QMenu:
        """Создание меню очистки кэша с поддержкой подменю новелл и элидирования."""
        menu = QMenu(self)
        menu.setToolTipsVisible(True)

        action_clear_all = menu.addAction("Очистить весь кэш")
        action_clear_all.triggered.connect(self._clear_cache)

        if self.current_novel_id:
            action_clear_current = menu.addAction("Очистить кэш текущей новеллы")
            action_clear_current.triggered.connect(
                lambda checked: self._clear_novel_cache(self.current_novel_id)
            )

        cached_novels = self.cache.get_all_cached_novels()
        if cached_novels:
            menu.addSeparator()
            novels_submenu = menu.addMenu("Очистить кэш новеллы")
            novels_submenu.setToolTipsVisible(True)
            novels_submenu.ensurePolished()

            fm = QFontMetrics(novels_submenu.font())

            for novel in cached_novels:
                name = novel.get("name", "")
                elided_name = fm.elidedText(name, Qt.TextElideMode.ElideRight, MAX_MENU_NOVEL_NAME_WIDTH)
                action = novels_submenu.addAction(elided_name.replace("&", "&&"))
                if elided_name != name:
                    action.setToolTip(name)
                action.triggered.connect(
                    lambda checked, nid=novel["id"]: self._clear_novel_cache(nid)
                )

        return menu

    def _show_clear_cache_menu(self):
        menu = self._create_clear_cache_menu()
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        try:
            menu.exec(self.clear_cache_button.mapToGlobal(self.clear_cache_button.rect().bottomLeft()))
        finally:
            menu.deleteLater()

    def _clear_cache(self):
        """Очистка кэша с подтверждением"""
        if ask_confirmation(
            self,
            "Очистка кэша",
            "Вы действительно хотите очистить весь кэш скачанных глав и временные файлы?",
            default_no=True,
        ):
            try:
                self.cache.clear_all_cache()
                show_info_message(self, "Успех", "Кэш успешно очищен.")
                self.cache_cleared.emit()
            except Exception as e:
                show_warning_message(self, "Ошибка", f"Не удалось очистить кэш:\n{e}")

    def _clear_novel_cache(self, novel_id: str):
        """Очистка кэша определенной новеллы"""
        if ask_confirmation(
            self,
            "Очистка кэша",
            "Вы действительно хотите очистить кэш скачанных глав для этой новеллы?",
            default_no=True,
        ):
            try:
                self.cache.clear_novel_cache(novel_id)
                show_info_message(self, "Успех", "Кэш новеллы успешно очищен.")
                self.cache_cleared.emit()
            except Exception as e:
                show_warning_message(self, "Ошибка", f"Не удалось очистить кэш:\n{e}")

    def get_selected_formats(self) -> List[str]:
        """Возвращает список выбранных форматов"""
        return [
            format_name
            for format_name, checkbox in self.format_checkboxes.items()
            if checkbox.isChecked()
        ]

    def get_save_directory(self) -> str:
        """Возвращает выбранный каталог для сохранения"""
        return self.path_edit.text()

    def set_save_directory(self, directory: str) -> bool:
        """Устанавливает каталог для сохранения и планирует сохранение настройки."""
        return self._apply_save_directory(directory).ok

    def get_options(self) -> Dict[str, bool]:
        """Возвращает словарь с настройками опций"""
        return {key: checkbox.isChecked() for key, checkbox in self.option_checkboxes.items()}

    def get_focus_chain(self) -> List[QWidget]:
        """Возвращает виджеты настроек в порядке табуляции."""
        chain: List[QWidget] = []

        checkbox = self.option_checkboxes.get("cache_chapters")
        if checkbox is not None:
            chain.append(checkbox)
            
        chain.append(self.clear_cache_button)

        for key in ["download_cover", "download_images", "compress_images", "add_translator", "group_by_volumes"]:
            checkbox = self.option_checkboxes.get(key)
            if checkbox is not None:
                chain.append(checkbox)

        for key in CREATORS:
            checkbox = self.format_checkboxes.get(key)
            if checkbox is not None:
                chain.append(checkbox)

        chain.append(self.path_edit)
        chain.append(self.browse_button)
        chain.append(self.download_button)
        return chain 