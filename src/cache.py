"""
Модуль для работы с кэшем скачанных глав (SQLite)
"""

import atexit
import os
import sqlite3
import threading
from typing import Any, Dict, List, Optional, Sequence, Tuple
import shutil

from .settings import USER_DATA_DIR

_INSERT_CHAPTER_SQL = (
    "INSERT OR REPLACE INTO chapters (novel_id, branch_id, volume, number, name, raw_html) "
    "VALUES (?, ?, ?, ?, ?, ?)"
)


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
        with self._db_lock, self.conn:
            version = self.conn.execute("PRAGMA user_version").fetchone()[0]
            if version < 1:
                self.conn.execute("DROP TABLE IF EXISTS chapters")
                
                self.conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS chapters (
                        novel_id TEXT,
                        branch_id TEXT,
                        volume TEXT,
                        number TEXT,
                        name TEXT,
                        raw_html TEXT,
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
                self.conn.execute("PRAGMA user_version = 1")

    def save_novel_info(self, novel_id: str, name: str):
        """Сохранение информации о новелле для отображения в списке кэша."""
        with self._db_lock, self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO novels (novel_id, name) VALUES (?, ?)",
                (str(novel_id), name)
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
            return [{"id": row[0], "name": row[1] or f"Новелла {row[0]}"} for row in cursor.fetchall()]

    def get_chapter(
        self, novel_id: str, branch_id: str, volume: str, number: str
    ) -> Optional[Dict[str, Any]]:
        """Получение закэшированной главы."""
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
                return {
                    "volume": str(volume),
                    "number": str(number),
                    "name": row[0],
                    "html": row[1],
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
        rows: Sequence[Tuple[Any, Any, Any, Any, Optional[str], Any]],
    ) -> None:
        """Пакетное сохранение глав в кэш — одна транзакция на весь батч."""
        if not rows:
            return
        normalized_rows = [
            (str(r[0]), str(r[1]), str(r[2]), str(r[3]), r[4], r[5])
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
        raw_html: str,
    ) -> None:
        """Сохранение одной главы в кэш."""
        self.save_chapters([(novel_id, branch_id, volume, number, name, raw_html)])

    def clear_novel_cache(self, novel_id: str, clear_images: bool = True):
        """Очистка кэша (и изображений) для конкретной новеллы."""
        folder_basename = f"cache_images_{novel_id}"
        with self._db_lock, self.conn:
            self.conn.execute("DELETE FROM chapters WHERE novel_id = ?", (str(novel_id),))
            self.conn.execute("DELETE FROM novels WHERE novel_id = ?", (str(novel_id),))
            if clear_images:
                self.conn.execute("DELETE FROM images WHERE folder = ?", (folder_basename,))
        
        if clear_images:
            temp_dir = os.path.join(self.cache_dir, f"cache_images_{novel_id}")
            if os.path.exists(temp_dir):
                try:
                    shutil.rmtree(temp_dir)
                except OSError:
                    pass

    def clear_all_cache(self, clear_images: bool = True):
        """Очистка всего кэша (и папки temp)."""
        with self._db_lock:
            with self.conn:
                self.conn.execute("DELETE FROM chapters")
                self.conn.execute("DELETE FROM novels")
                if clear_images:
                    self.conn.execute("DELETE FROM images")
            self.conn.execute("VACUUM")
        
        if clear_images:
            temp_dir = self.cache_dir
            if os.path.exists(temp_dir):
                for item in os.listdir(temp_dir):
                    if item.startswith("cache_images_"):
                        item_path = os.path.join(temp_dir, item)
                        try:
                            if os.path.isdir(item_path):
                                shutil.rmtree(item_path)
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
