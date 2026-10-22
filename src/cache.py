"""
Модуль для работы с кэшем скачанных глав (SQLite)
"""

import atexit
import logging
import os
import re
import shutil
import sqlite3
import threading
import urllib.parse
import zlib
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from .novel_service import clean_novel_title, safe_novel_id
from .settings import USER_DATA_DIR

logger = logging.getLogger(__name__)

_INSERT_CHAPTER_SQL = (
    "INSERT OR REPLACE INTO chapters (novel_id, branch_id, volume, number, name, raw_html) "
    "VALUES (?, ?, ?, ?, ?, ?)"
)

_WINDOWS_RESERVED = frozenset({
    "CON", "PRN", "AUX", "NUL",
    "CONIN$", "CONOUT$",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
    *(f"COM{c}" for c in "¹²³"),
    *(f"LPT{c}" for c in "¹²³"),
})


def valid_image_basename(name: str) -> bool:
    """Проверка, что имя файла безопасно и представляет собой одиночное имя файла без путей."""
    if not isinstance(name, str) or not name:
        return False
    if name in {".", ".."} or len(name) > 255:
        return False
    if name != name.rstrip(" ."):
        return False
    if re.search(r'[\\/*?:"<>|\x00-\x1f]', name):
        return False
    first_part = name.split(".")[0].rstrip(" ").upper()
    if first_part in _WINDOWS_RESERVED:
        return False
    return True


def resolve_safe_image_path(
    folder: Union[str, Path],
    filename: str,
    must_exist: bool = False,
) -> Optional[Path]:
    """Разрешает путь к файлу строго внутри каталога folder."""
    if not valid_image_basename(filename):
        return None
    try:
        root = Path(folder).resolve()
        candidate = (root / filename).resolve()
        if os.path.normcase(str(candidate.parent)) != os.path.normcase(str(root)):
            return None
        if candidate.exists() and not candidate.is_file():
            return None
        if must_exist and not candidate.is_file():
            return None
        return candidate
    except (ValueError, OSError, RuntimeError):
        return None


def extract_local_image_filename(src: Any, prefix: str = "images/") -> Optional[str]:
    """Извлекает и валидирует безопасное локальное имя файла изображения из URL или атрибута src."""
    if not src or not isinstance(src, str):
        return None
    raw = src.strip()
    if not raw or raw.startswith("data:"):
        return None
    try:
        url = urllib.parse.urlsplit(raw)
    except ValueError:
        return None
    if url.scheme or url.netloc:
        return None

    path = urllib.parse.unquote(url.path).replace("\\", "/")
    if prefix:
        if not path.startswith(prefix):
            return None
        candidate_name = path[len(prefix):]
    else:
        candidate_name = path

    if "/" in candidate_name or not valid_image_basename(candidate_name):
        return None

    return candidate_name


def _pack_html(html: Any) -> bytes:
    """Сжатие HTML (str, bytes, bytearray, memoryview) в zlib BLOB."""
    if isinstance(html, (bytes, bytearray, memoryview)):
        text = bytes(html).decode("utf-8")
    elif html is None:
        text = ""
    else:
        text = str(html)
    return zlib.compress(text.encode("utf-8"), level=6)


def _unpack_html(blob: Any) -> Optional[str]:
    """Распаковка HTML из zlib BLOB с fallback на сырой UTF-8 и TEXT-записи."""
    if isinstance(blob, (bytes, bytearray, memoryview)):
        raw_bytes = bytes(blob)
        try:
            return zlib.decompress(raw_bytes).decode("utf-8")
        except zlib.error:
            try:
                return raw_bytes.decode("utf-8")
            except UnicodeDecodeError:
                return None
        except UnicodeDecodeError:
            return None
    if blob is None:
        return ""
    return str(blob)


def _extract_safe_image_filename(img_url: str) -> Optional[str]:
    """Извлекает безопасное имя файла из URL или относительного пути изображения."""
    if not img_url or not isinstance(img_url, str) or img_url.startswith("data:"):
        return None
    try:
        parsed = urllib.parse.urlsplit(img_url)
        path = urllib.parse.unquote(parsed.path)
    except Exception:
        return None

    if path.endswith(("/", "\\")):
        return None

    normalized = path.replace("\\", "/")
    segments = normalized.split("/")
    if any(part in (".", "..") for part in segments):
        return None

    filename = os.path.basename(normalized)
    if not valid_image_basename(filename):
        return None
    return filename


class ChapterCache:
    """Менеджер кэша глав на основе SQLite."""

    def __init__(self, db_path: Optional[str] = None, cache_dir: Optional[str] = None):
        if db_path is None:
            db_path = os.path.join(USER_DATA_DIR, "cache", "cache.db")
        if cache_dir is None:
            if db_path != ":memory:":
                cache_dir = os.path.dirname(db_path) or "."
            else:
                import tempfile
                cache_dir = tempfile.mkdtemp(prefix="ranobe_cache_")
                self._owns_cache_dir = True
            
        self.db_path = db_path
        self.cache_dir = cache_dir
        if not hasattr(self, "_owns_cache_dir"):
            self._owns_cache_dir = False
        self._conn = None
        self._db_lock = threading.RLock()
        self._init_db()
        atexit.register(self.close)

    def close(self):
        """Закрытие соединения перед выходом."""
        if hasattr(atexit, "unregister"):
            atexit.unregister(self.close)
        with self._db_lock:
            if self._conn:
                self._conn.close()
                self._conn = None
            if self._owns_cache_dir and os.path.exists(self.cache_dir):
                try:
                    shutil.rmtree(self.cache_dir)
                except OSError:
                    pass

    @property
    def conn(self) -> sqlite3.Connection:
        """Получение или создание подключения к БД (одно на все потоки)."""
        with self._db_lock:
            if self._conn is None:
                self._conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=30.0)
                if self.db_path != ":memory:":
                    self._conn.execute("PRAGMA journal_mode=WAL;")
                self._conn.execute("PRAGMA synchronous=NORMAL;")
                self._conn.execute("PRAGMA temp_store=MEMORY;")
                self._conn.execute("PRAGMA cache_size=-16000;")
            return self._conn

    def _init_db(self):
        """Инициализация таблиц базы данных."""
        db_dir = os.path.dirname(self.db_path)
        if db_dir:
            os.makedirs(db_dir, exist_ok=True)
        needs_vacuum = False
        with self._db_lock:
            with self.conn:
                version = self.conn.execute("PRAGMA user_version").fetchone()[0]
                if version < 1:
                    self.conn.execute("DROP TABLE IF EXISTS chapters")
                    self.conn.execute("DROP TABLE IF EXISTS novels")
                    self.conn.execute("DROP TABLE IF EXISTS images")
                    needs_vacuum = True

                self.conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS chapters (
                        novel_id TEXT,
                        branch_id TEXT,
                        volume TEXT,
                        number TEXT,
                        name TEXT,
                        raw_html BLOB,
                        PRIMARY KEY (novel_id, branch_id, volume, number)
                    )
                    """
                )
                self.conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS novels (
                        novel_id TEXT PRIMARY KEY,
                        name TEXT
                    )
                    """
                )
                self.conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS images (
                        folder TEXT NOT NULL,
                        url TEXT NOT NULL,
                        filename TEXT NOT NULL,
                        size INTEGER,
                        PRIMARY KEY (folder, url)
                    )
                    """
                )
                if version < 1:
                    self.conn.execute("PRAGMA user_version = 1")

            if needs_vacuum:
                self.vacuum()

    def vacuum(self) -> bool:
        """Выполняет VACUUM и усечение WAL для физического освобождения места на диске."""
        if self.db_path == ":memory:":
            return False
        with self._db_lock:
            try:
                self.conn.execute("VACUUM")
                self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                return True
            except sqlite3.Error as e:
                logger.warning("Не удалось физически уменьшить файл кэша: %s", e, exc_info=True)
                return False

    def save_novel_info(self, novel_id: str, name: str):
        """Сохранение информации о новелле для отображения в списке кэша."""
        cleaned_name = clean_novel_title(name) or (str(name).strip() if name else "") or f"Новелла {novel_id}"
        with self._db_lock, self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO novels (novel_id, name) VALUES (?, ?)",
                (str(novel_id), cleaned_name)
            )

    def get_all_cached_novels(self) -> List[Dict[str, str]]:
        """Возвращает список всех закэшированных новелл."""
        with self._db_lock:
            cursor = self.conn.cursor()
            cursor.execute(
                """
                SELECT DISTINCT c.novel_id, n.name 
                FROM chapters c
                LEFT JOIN novels n ON c.novel_id = n.novel_id
                """
            )
            return [
                {
                    "id": row[0],
                    "name": clean_novel_title(row[1]) if row[1] else f"Новелла {row[0]}",
                }
                for row in cursor.fetchall()
            ]

    def get_chapter(
        self, novel_id: str, branch_id: str, volume: str, number: str
    ) -> Optional[Dict[str, Any]]:
        """Получение закэшированной главы (при повреждении удаляет битую запись)."""
        with self._db_lock:
            cursor = self.conn.cursor()
            cursor.execute(
                """
                SELECT name, raw_html FROM chapters
                WHERE novel_id = ? AND branch_id = ? AND volume = ? AND number = ?
                """,
                (str(novel_id), str(branch_id), str(volume), str(number)),
            )
            row = cursor.fetchone()
            if row:
                html = _unpack_html(row[1])
                if html is None:
                    logger.warning(
                        "Кэш повреждён для главы novel_id=%s, branch_id=%s, vol=%s, num=%s. Удаление битой записи.",
                        novel_id, branch_id, volume, number,
                    )
                    with self.conn:
                        self.conn.execute(
                            """
                            DELETE FROM chapters
                            WHERE novel_id = ? AND branch_id = ? AND volume = ? AND number = ?
                            """,
                            (str(novel_id), str(branch_id), str(volume), str(number)),
                        )
                    return None

                return {
                    "volume": str(volume),
                    "number": str(number),
                    "name": row[0],
                    "html": html,
                }
            return None

    def get_cached_chapters(self, novel_id: str) -> set:
        """Получение набора ключей (branch_id, volume, number) закэшированных глав для новеллы."""
        with self._db_lock:
            cursor = self.conn.cursor()
            cursor.execute(
                """
                SELECT branch_id, volume, number FROM chapters
                WHERE novel_id = ?
                """,
                (str(novel_id),),
            )
            return set(cursor.fetchall())

    def save_chapters(
        self,
        rows: Sequence[Tuple[Any, Any, Any, Any, Optional[str], Union[str, bytes, bytearray, memoryview, None]]],
    ) -> None:
        """Пакетное сохранение глав в кэш — одна транзакция на весь батч со сжатием HTML."""
        if not rows:
            return
        normalized_rows = [
            (str(r[0]), str(r[1]), str(r[2]), str(r[3]), r[4], _pack_html(r[5]))
            for r in rows
        ]
        with self._db_lock, self.conn:
            self.conn.executemany(_INSERT_CHAPTER_SQL, normalized_rows)

    def save_chapter(
        self,
        novel_id: Any,
        branch_id: Any,
        volume: Any,
        number: Any,
        name: Optional[str],
        raw_html: Union[str, bytes, bytearray, memoryview, None],
    ) -> None:
        """Сохранение одной главы в кэш."""
        self.save_chapters([(novel_id, branch_id, volume, number, name, raw_html)])

    def delete_chapters(
        self, novel_id: Any, chapter_keys: Sequence[Tuple[Any, Any, Any]]
    ) -> None:
        """Удаление списка глав (branch_id, volume, number) для новеллы из кэша."""
        if not chapter_keys:
            return
        novel_id_str = str(novel_id)
        has_remaining = False
        with self._db_lock, self.conn:
            self.conn.executemany(
                """
                DELETE FROM chapters
                WHERE novel_id = ? AND branch_id = ? AND volume = ? AND number = ?
                """,
                [(novel_id_str, str(b), str(v), str(n)) for b, v, n in chapter_keys],
            )
            cursor = self.conn.cursor()
            cursor.execute("SELECT 1 FROM chapters WHERE novel_id = ? LIMIT 1", (novel_id_str,))
            has_remaining = cursor.fetchone() is not None
            if not has_remaining:
                self.conn.execute("DELETE FROM novels WHERE novel_id = ?", (novel_id_str,))
                folder_basename = self.get_image_folder_basename(novel_id_str, is_cached=True)
                temp_basename = self.get_image_folder_basename(novel_id_str, is_cached=False)
                self.conn.execute(
                    "DELETE FROM images WHERE folder IN (?, ?)",
                    (folder_basename, temp_basename),
                )

        if not has_remaining:
            self._purge_novel_images(novel_id_str)

    def delete_chapter(
        self, novel_id: Any, branch_id: Any, volume: Any, number: Any
    ) -> None:
        """Удаление одной главы из кэша."""
        self.delete_chapters(novel_id, [(branch_id, volume, number)])

    @classmethod
    def get_image_folder_name(cls, novel_id: Any, is_cached: bool = True) -> str:
        """Имя папки картинок (для базы данных и относительных путей)."""
        sid = safe_novel_id(novel_id)
        prefix = "cache_images_" if is_cached else "temp_images_"
        return f"{prefix}{sid}"

    @classmethod
    def resolve_image_dir(cls, cache_dir: str, novel_id: Any, is_cached: bool = True) -> str:
        """Абсолютный проверенный путь к папке картинок новеллы с защитой от Path Traversal."""
        folder_basename = cls.get_image_folder_name(novel_id, is_cached=is_cached)
        real_cache_dir = os.path.realpath(cache_dir)
        real_full_path = os.path.realpath(os.path.join(real_cache_dir, folder_basename))

        norm_base = os.path.normcase(real_cache_dir)
        norm_full = os.path.normcase(real_full_path)
        try:
            common = os.path.commonpath([norm_base, norm_full])
        except ValueError:
            raise ValueError(f"Недопустимый путь кэша: {real_full_path}")

        if common != norm_base:
            raise ValueError(f"Недопустимый путь кэша: {real_full_path}")
        return real_full_path

    def get_image_folder_basename(self, novel_id: Any, is_cached: bool = True) -> str:
        """Имя папки картинок для текущего экземпляра кэша."""
        return self.get_image_folder_name(novel_id, is_cached=is_cached)

    def get_image_dir(self, novel_id: Any, is_cached: bool = True) -> str:
        """Абсолютный проверенный путь к папке картинок в текущей cache_dir."""
        return self.resolve_image_dir(self.cache_dir, novel_id, is_cached=is_cached)

    def resolve_cached_image_path(self, novel_id: Any, img_url: str) -> Optional[str]:
        """Поиск локального файла изображения (в постоянном или временном кэше)."""
        filename = _extract_safe_image_filename(img_url)
        if not filename:
            return None
        for is_cached in (True, False):
            try:
                folder = self.get_image_dir(novel_id, is_cached=is_cached)
                safe_path = resolve_safe_image_path(folder, filename, must_exist=True)
                if safe_path is not None:
                    return str(safe_path)
            except (ValueError, OSError):
                continue
        return None

    def cleanup_temp_images(self, novel_id: Any) -> None:
        """Удаление временной папки картинок сессии для новеллы."""
        try:
            temp_dir = self.get_image_dir(novel_id, is_cached=False)
            if os.path.exists(temp_dir):
                shutil.rmtree(temp_dir, ignore_errors=True)
        except (ValueError, OSError):
            pass

    def _purge_novel_images(self, novel_id: Any) -> None:
        """Удаление физических папок картинок новеллы с диска."""
        for is_cached in (True, False):
            try:
                target_dir = self.get_image_dir(novel_id, is_cached=is_cached)
                if os.path.exists(target_dir):
                    shutil.rmtree(target_dir, ignore_errors=True)
            except (ValueError, OSError):
                pass

    def clear_novel_cache(self, novel_id: str, clear_images: bool = True):
        """Очистка кэша (и изображений) для конкретной новеллы."""
        folder_basename = self.get_image_folder_basename(novel_id, is_cached=True)
        temp_basename = self.get_image_folder_basename(novel_id, is_cached=False)
        with self._db_lock, self.conn:
            self.conn.execute("DELETE FROM chapters WHERE novel_id = ?", (str(novel_id),))
            self.conn.execute("DELETE FROM novels WHERE novel_id = ?", (str(novel_id),))
            if clear_images:
                self.conn.execute(
                    "DELETE FROM images WHERE folder IN (?, ?)",
                    (folder_basename, temp_basename),
                )

        if clear_images:
            self._purge_novel_images(novel_id)

    def clear_all_cache(self, clear_images: bool = True):
        """Очистка всего кэша (и папки temp)."""
        with self._db_lock:
            with self.conn:
                self.conn.execute("DELETE FROM chapters")
                self.conn.execute("DELETE FROM novels")
                if clear_images:
                    self.conn.execute("DELETE FROM images")
        self.vacuum()
        
        if clear_images:
            temp_dir = self.cache_dir
            if os.path.exists(temp_dir):
                for item in os.listdir(temp_dir):
                    if item.startswith("cache_images_") or item.startswith("temp_images_"):
                        item_path = os.path.join(temp_dir, item)
                        try:
                            if os.path.isdir(item_path):
                                shutil.rmtree(item_path, ignore_errors=True)
                            else:
                                os.remove(item_path)
                        except OSError:
                            pass

    def get_cached_image(self, folder_basename: str, url: str) -> Optional[Dict[str, Any]]:
        """Получение информации о закэшированном изображении."""
        with self._db_lock:
            cursor = self.conn.cursor()
            cursor.execute(
                "SELECT filename, size FROM images WHERE folder = ? AND url = ?",
                (folder_basename, url)
            )
            row = cursor.fetchone()
            if row:
                return {"filename": row[0], "size": row[1]}
            return None

    def save_image(self, folder_basename: str, url: str, filename: str, size: int):
        """Сохранение информации о скачанном изображении."""
        with self._db_lock, self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO images (folder, url, filename, size) VALUES (?, ?, ?, ?)",
                (folder_basename, url, filename, size)
            )
