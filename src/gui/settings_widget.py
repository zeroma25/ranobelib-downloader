"""
Виджет с настройками для выбора формата скачивания и пути сохранения
"""

from typing import Any, Dict, List

from PyQt6.QtCore import pyqtSignal, QPoint, QSize, QTimer, Qt
from PyQt6.QtGui import QFontMetrics
from PyQt6.QtWidgets import (
    QAbstractButton,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..cache import ChapterCache
from ..creators import CREATORS
from ..settings import settings, prepare_save_directory, SaveDirectoryResult
from .floating import FloatingMenu
from .resources import SVG_CLEAR_CACHE, SVG_DOWNLOAD, get_svg_icon
from .utils import ask_confirmation, show_info_message, show_warning_message
from .widgets import create_horizontal_separator, create_icon_button, GlyphCheckBox, PathLineEdit


MAX_MENU_NOVEL_NAME_WIDTH = 320


def format_chapter_count(count: int) -> str:
    """Форматирует число глав с правильным склонением на русском языке."""
    rem100 = count % 100
    rem10 = count % 10
    if 11 <= rem100 <= 19:
        word = "глав"
    elif rem10 == 1:
        word = "глава"
    elif 2 <= rem10 <= 4:
        word = "главы"
    else:
        word = "глав"
    return f"{count} {word}"


class SettingsWidget(QWidget):
    """Виджет с настройками для скачивания"""

    settings_changed = pyqtSignal()
    cache_cleared = pyqtSignal()
    formats_changed = pyqtSignal()

    def __init__(self, cache: ChapterCache):
        super().__init__()
        self.cache = cache
        self.format_checkboxes: Dict[str, QAbstractButton] = {}
        self.option_checkboxes = {}
        self.current_novel_id = None
        self.download_panel = None
        self.summary_label = None
        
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
        main_layout.setSpacing(4)

        settings_title_label = QLabel("Настройки")
        settings_title_label.setObjectName("settingsTitleLabel")
        font = settings_title_label.font()
        font.setBold(True)
        settings_title_label.setFont(font)
        main_layout.addWidget(settings_title_label)

        self.settings_card = QFrame()
        self.settings_card.setObjectName("settingsCard")
        card_layout = QVBoxLayout(self.settings_card)
        card_layout.setContentsMargins(10, 8, 10, 8)
        card_layout.setSpacing(4)

        cache_header = QLabel("КЭШ")
        cache_header.setObjectName("settingsSectionHeader")
        card_layout.addWidget(cache_header)

        cache_layout = QHBoxLayout()
        cache_layout.setContentsMargins(0, 0, 0, 0)

        self.option_checkboxes["cache_chapters"] = GlyphCheckBox("Локальный кэш")
        self.option_checkboxes["cache_chapters"].setToolTip(
            "Сохранять главы на устройстве и использовать их при повторных запросах"
        )
        cache_layout.addWidget(self.option_checkboxes["cache_chapters"])
        cache_layout.addStretch()

        self.clear_cache_button = create_icon_button(
            get_svg_icon(SVG_CLEAR_CACHE),
            "Очистка кэша",
            size=20,
            icon_size=18,
            object_name="clearCacheButton",
            flat=True,
            pointing_hand=True,
        )
        self.clear_cache_button.setAccessibleName("Очистить кэш")
        self.clear_cache_button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.clear_cache_button.clicked.connect(self._show_clear_cache_menu)

        cache_layout.addWidget(self.clear_cache_button)
        card_layout.addLayout(cache_layout)

        card_layout.addSpacing(8)
        card_layout.addWidget(create_horizontal_separator("settingsSeparator"))
        card_layout.addSpacing(8)

        content_header = QLabel("СОДЕРЖИМОЕ")
        content_header.setObjectName("settingsSectionHeader")
        card_layout.addWidget(content_header)

        self.option_checkboxes["download_cover"] = GlyphCheckBox("Обложка")
        self.option_checkboxes["download_cover"].setToolTip("Скачивать обложку новеллы")
        card_layout.addWidget(self.option_checkboxes["download_cover"])

        self.option_checkboxes["download_images"] = GlyphCheckBox("Изображения в главах")
        self.option_checkboxes["download_images"].setToolTip(
            "Скачивать изображения из глав"
        )
        card_layout.addWidget(self.option_checkboxes["download_images"])

        self.option_checkboxes["compress_images"] = GlyphCheckBox("Сжатие изображений")
        self.option_checkboxes["compress_images"].setToolTip(
            "Ограничивать высоту/ширину изображений до 800px"
        )
        card_layout.addWidget(self.option_checkboxes["compress_images"])

        card_layout.addSpacing(8)
        card_layout.addWidget(create_horizontal_separator("settingsSeparator"))
        card_layout.addSpacing(8)

        style_header = QLabel("ОФОРМЛЕНИЕ")
        style_header.setObjectName("settingsSectionHeader")
        card_layout.addWidget(style_header)

        self.option_checkboxes["add_translator"] = GlyphCheckBox("Данные о переводчике")
        self.option_checkboxes["add_translator"].setToolTip(
            "Добавлять строку с переводчиком после названия главы"
        )
        card_layout.addWidget(self.option_checkboxes["add_translator"])

        self.option_checkboxes["group_by_volumes"] = GlyphCheckBox("Группировка глав по томам")
        self.option_checkboxes["group_by_volumes"].setToolTip(
            "Группировать по томам вместо указания тома в названии главы"
        )
        card_layout.addWidget(self.option_checkboxes["group_by_volumes"])

        self.option_checkboxes["split_by_volumes"] = GlyphCheckBox("Каждый том в отдельный файл")
        self.option_checkboxes["split_by_volumes"].setToolTip(
            "Сохранять каждый том новеллы в отдельный файл книги"
        )
        card_layout.addWidget(self.option_checkboxes["split_by_volumes"])

        main_layout.addWidget(self.settings_card)
        main_layout.addStretch()

        self.download_panel = self._create_download_panel()

    def _create_download_panel(self) -> QFrame:
        """Создает нижнюю панель с выбором форматов, каталогом и кнопкой скачивания."""
        panel = QFrame()
        panel.setObjectName("downloadPanel")

        main_panel_layout = QHBoxLayout(panel)
        main_panel_layout.setContentsMargins(10, 8, 10, 8)
        main_panel_layout.setSpacing(36)

        left_layout = QGridLayout()
        left_layout.setSpacing(8)
        left_layout.setContentsMargins(0, 0, 0, 0)

        formats_label = QLabel("ФОРМАТЫ")
        formats_label.setObjectName("downloadSectionHeader")
        left_layout.addWidget(formats_label, 0, 0, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)

        formats_hbox = QHBoxLayout()
        formats_hbox.setSpacing(8)
        formats_hbox.setContentsMargins(0, 0, 0, 0)

        for format_name, creator_cls in CREATORS.items():
            btn = QPushButton(format_name)
            btn.setObjectName("formatChip")
            btn.setCheckable(True)
            btn.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(creator_cls.description or format_name)
            btn.setFixedSize(70, 28)
            formats_hbox.addWidget(btn)
            self.format_checkboxes[format_name] = btn

        formats_hbox.addStretch()
        left_layout.addLayout(formats_hbox, 0, 1)

        path_label = QLabel("КАТАЛОГ")
        path_label.setObjectName("downloadSectionHeader")
        left_layout.addWidget(path_label, 1, 0, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)

        self.path_edit = PathLineEdit()
        self.path_edit.setFixedHeight(28)
        self.path_edit.setText("downloads")
        self.path_edit.browse_requested.connect(self._browse_directory)
        self.browse_button = self.path_edit.browse_button

        left_layout.addWidget(self.path_edit, 1, 1)

        novel_folder_checkbox = GlyphCheckBox("Отдельная папка для каждой новеллы")
        novel_folder_checkbox.setToolTip(
            "Сохранять книги в подпапку с названием новеллы"
        )
        self.option_checkboxes["save_in_novel_folder"] = novel_folder_checkbox
        left_layout.addWidget(novel_folder_checkbox, 2, 1)

        left_layout.setColumnStretch(0, 0)
        left_layout.setColumnStretch(1, 1)

        main_panel_layout.addLayout(left_layout, 1)

        right_layout = QVBoxLayout()
        right_layout.setSpacing(4)
        right_layout.setContentsMargins(0, 0, 0, 0)

        self.summary_label = QLabel("Новелла не загружена")
        self.summary_label.setObjectName("downloadSummaryLabel")
        self.summary_label.setProperty("state", "idle")
        self.summary_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        right_layout.addWidget(self.summary_label)

        self.download_button = QPushButton(" Скачать")
        self.download_button.setObjectName("downloadButton")
        self.download_button.setIcon(get_svg_icon(SVG_DOWNLOAD))
        self.download_button.setIconSize(QSize(18, 18))
        self.download_button.setMinimumSize(230, 46)
        self.download_button.setMaximumSize(230, 60)
        self.download_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        right_layout.addWidget(self.download_button)

        main_panel_layout.addLayout(right_layout, 0)

        self.update_download_summary(novel_loaded=False, selected_chapters_count=0)

        return panel

    def update_download_summary(self, novel_loaded: bool, selected_chapters_count: int) -> None:
        """Обновляет строку-сводку над кнопкой скачивания и доступность кнопки."""
        if not hasattr(self, "summary_label") or self.summary_label is None:
            return
        if not hasattr(self, "download_button") or self.download_button is None:
            return

        selected_formats = self.get_selected_formats()
        cache_only = (
            self.option_checkboxes.get("cache_chapters") is not None
            and self.option_checkboxes["cache_chapters"].isChecked()
        )

        if not novel_loaded:
            self.summary_label.setText("Новелла не загружена")
            self.summary_label.setProperty("state", "idle")
            self.download_button.setEnabled(False)
        elif selected_chapters_count == 0:
            self.summary_label.setText("Не выбраны главы")
            self.summary_label.setProperty("state", "warning")
            self.download_button.setEnabled(False)
        elif not selected_formats and not cache_only:
            count_str = format_chapter_count(selected_chapters_count)
            self.summary_label.setText(f"{count_str} → выберите формат")
            self.summary_label.setProperty("state", "warning")
            self.download_button.setEnabled(False)
        else:
            count_str = format_chapter_count(selected_chapters_count)
            if selected_formats:
                formats_str = ", ".join(selected_formats)
            else:
                formats_str = "только кэш"
            self.summary_label.setText(f"{count_str} → {formats_str}")
            self.summary_label.setProperty("state", "ready")
            self.download_button.setEnabled(True)

        self.summary_label.style().unpolish(self.summary_label)
        self.summary_label.style().polish(self.summary_label)

    def closeEvent(self, event):
        if hasattr(self, "download_panel") and self.download_panel is not None and self.download_panel.parent() is None:
            self.download_panel.close()
        super().closeEvent(event)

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
        self._update_compress_enabled()

    def _connect_signals(self):
        """Подключение сигналов к слотам"""
        for key, checkbox in self.option_checkboxes.items():
            checkbox.stateChanged.connect(lambda state, k=key: self._save_option(k, bool(state)))

        if "download_cover" in self.option_checkboxes:
            self.option_checkboxes["download_cover"].stateChanged.connect(lambda: self._update_compress_enabled())
        if "download_images" in self.option_checkboxes:
            self.option_checkboxes["download_images"].stateChanged.connect(lambda: self._update_compress_enabled())

        for btn in self.format_checkboxes.values():
            btn.toggled.connect(self._save_formats)

    def _update_compress_enabled(self):
        """Включает или выключает чекбокс сжатия в зависимости от выбора картинок/обложки."""
        has_images = (
            self.option_checkboxes.get("download_cover", None) is not None
            and self.option_checkboxes.get("download_images", None) is not None
            and (
                self.option_checkboxes["download_cover"].isChecked()
                or self.option_checkboxes["download_images"].isChecked()
            )
        )
        if "compress_images" in self.option_checkboxes:
            self.option_checkboxes["compress_images"].setEnabled(has_images)

    def _save_option(self, key: str, value: Any):
        """Сохранение отдельной настройки"""
        if self._loading:
            return
        settings.update(key, value)
        self._pending_updates[key] = value
        self._save_timer.start()
        if key == "cache_chapters":
            self.formats_changed.emit()

    def _save_formats(self):
        """Сохранение выбранных форматов"""
        if self._loading:
            return
        selected = self.get_selected_formats()
        settings.update("selected_formats", selected)
        self._pending_updates["selected_formats"] = selected
        self._save_timer.start()
        self.formats_changed.emit()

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

    def _create_clear_cache_menu(self) -> FloatingMenu:
        """Создание меню очистки кэша с поддержкой подменю новелл и элидирования."""
        menu = FloatingMenu(self)
        menu.setToolTipsVisible(True)

        action_clear_all = menu.addAction("Очистить весь кэш")
        action_clear_all.triggered.connect(self._clear_cache)

        cached_novels = self.cache.get_all_cached_novels()
        if self.current_novel_id and any(
            novel["id"] == str(self.current_novel_id) for novel in cached_novels
        ):
            action_clear_current = menu.addAction("Очистить кэш текущей новеллы")
            action_clear_current.triggered.connect(
                lambda checked: self._clear_novel_cache(self.current_novel_id)
            )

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
            pad = getattr(menu, "SHADOW_PADDING", 0)
            btn_pos = self.clear_cache_button.mapToGlobal(self.clear_cache_button.rect().bottomLeft())
            menu.exec(btn_pos - QPoint(pad, pad - 3))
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

        for key in [
            "download_cover",
            "download_images",
            "compress_images",
            "add_translator",
            "group_by_volumes",
            "split_by_volumes",
        ]:
            checkbox = self.option_checkboxes.get(key)
            if checkbox is not None:
                chain.append(checkbox)

        for key in CREATORS:
            checkbox = self.format_checkboxes.get(key)
            if checkbox is not None:
                chain.append(checkbox)

        chain.append(self.path_edit)
        chain.append(self.browse_button)
        checkbox = self.option_checkboxes.get("save_in_novel_folder")
        if checkbox is not None:
            chain.append(checkbox)
        chain.append(self.download_button)
        return chain
