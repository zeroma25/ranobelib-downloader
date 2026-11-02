"""
Модуль для работы с кэшем скачанных глав (SQLite)
"""

import atexit
import logging
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import threading
import time
import urllib.parse
import zlib
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from .novel_service import clean_novel_title, safe_novel_id
from .settings import USER_DATA_DIR

logger = logging.getLogger(__name__)

_INSERT_CHAPTER_SQL = (
    "INSERT OR REPLACE INTO chapters (novel_id, branch_id, volume, number, name, raw_html) "
    "VALUES (?, ?, ?, ?, ?, ?)"
)

_CHAPTERS_BODY_MODERN = (
    "chapters ( novel_id TEXT, branch_id TEXT, volume TEXT, number TEXT, "
    "name TEXT, raw_html BLOB, PRIMARY KEY (novel_id, branch_id, volume, number) )"
)
_CHAPTERS_BODY_MODERN_TEXT = (
    "chapters ( novel_id TEXT, branch_id TEXT, volume TEXT, number TEXT, "
    "name TEXT, raw_html TEXT, PRIMARY KEY (novel_id, branch_id, volume, number) )"
)
_CHAPTERS_BODY_LEGACY = (
    "chapters ( novel_id TEXT, branch_id TEXT, volume TEXT, number TEXT, "
    "name TEXT, html TEXT, PRIMARY KEY (novel_id, branch_id, volume, number) )"
)
_NOVELS_BODY = "novels ( novel_id TEXT PRIMARY KEY, name TEXT )"
_IMAGES_BODY = (
    "images ( folder TEXT NOT NULL, url TEXT NOT NULL, filename TEXT NOT NULL, "
    "size INTEGER, PRIMARY KEY (folder, url) )"
)

_KNOWN_TABLE_DDL = {
    "chapters": frozenset({
        "CREATE TABLE " + _CHAPTERS_BODY_MODERN,
        "CREATE TABLE " + _CHAPTERS_BODY_MODERN_TEXT,
        "CREATE TABLE " + _CHAPTERS_BODY_LEGACY,
    }),
    "novels": frozenset({"CREATE TABLE " + _NOVELS_BODY}),
    "images": frozenset({"CREATE TABLE " + _IMAGES_BODY}),
}
_KNOWN_TABLES = tuple(_KNOWN_TABLE_DDL)

_ROUTE_EMPTY = "empty"
_ROUTE_MODERN = "modern"
_ROUTE_LEGACY = "legacy"

_ARCHIVE_PREFIX = "legacy-cache-v0-"
_ARCHIVE_SUFFIX = ".bak"

_TEMP_IMAGES_DIR_PREFIX = "temp_images_"
_TEMP_IMAGES_TTL_SECONDS = 72 * 60 * 60


def build_migration_notice(archive_path: str) -> str:
    """Единый текст уведомления об успешной архивной миграции для GUI и CLI."""
    return (
        "Кэш обновлён.\n"
        "\n"
        f"Старая база кэша сохранена в архиве: {archive_path}.\n"
        "\n"
        "Старые главы не перенесены в новый кэш. Они будут загружаться заново по мере обращения.\n"
        "\n"
        "Архив содержит только БД. Сама миграция не изменяла файлы книг и изображений."
    )


_SQLITE_WHITESPACE_RE = re.compile(r"[ \t\n\f\r]+")


def _normalize_ddl(sql: Optional[str]) -> Optional[str]:
    """Канонический текст DDL: схлопывание пробелов SQLite, удаление IF NOT EXISTS."""
    if not sql:
        return None
    text = _SQLITE_WHITESPACE_RE.sub(" ", sql).strip(" \t\n\f\r")
    if text.endswith(";"):
        text = text[:-1].rstrip(" \t\n\f\r")
    if text[:27].lower() == "create table if not exists ":
        text = "CREATE TABLE " + text[27:]
    return text


def _sqlite_readonly_uri(path: str) -> str:
    """Кодированный SQLite URI для read-only открытия файла БД."""
    quoted = urllib.parse.quote(path.replace("\\", "/"), safe="/")
    return f"file:{quoted}?mode=ro"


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
                cache_dir = tempfile.mkdtemp(prefix="ranobe_cache_")
                self._owns_cache_dir = True
            
        self.db_path = db_path
        self.cache_dir = cache_dir
        if not hasattr(self, "_owns_cache_dir"):
            self._owns_cache_dir = False
        self._conn = None
        self._migration_archive_path: Optional[str] = None
        self._db_lock = threading.RLock()
        self._init_db()
        self.cleanup_stale_temp_image_dirs()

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

    def cleanup_stale_temp_image_dirs(self) -> None:
        """Удаление заброшенных временных папок изображений temp_images_* из корня кэша."""
        cutoff = time.time() - _TEMP_IMAGES_TTL_SECONDS
        try:
            with os.scandir(self.cache_dir) as scan:
                candidates = list(scan)
        except FileNotFoundError:
            return
        except OSError as exc:
            logger.warning(
                "Не удалось просканировать каталог кэша %s для очистки временных папок: %s",
                self.cache_dir, exc,
            )
            return

        for entry in candidates:
            path = entry.path
            try:
                if not entry.name.startswith(_TEMP_IMAGES_DIR_PREFIX):
                    continue
                entry_stat = entry.stat(follow_symlinks=False)
                if entry.is_symlink():
                    continue
                if getattr(entry_stat, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    continue
                if not stat.S_ISDIR(entry_stat.st_mode):
                    continue
                if entry_stat.st_mtime >= cutoff:
                    continue
                shutil.rmtree(path)
                logger.info("Удалена заброшенная временная папка изображений: %s", path)
            except FileNotFoundError:
                continue
            except OSError as exc:
                logger.warning(
                    "Не удалось удалить заброшенную временную папку %s: %s. "
                    "Повторная попытка будет выполнена при следующем запуске.",
                    path, exc,
                )

    @property
    def conn(self) -> sqlite3.Connection:
        """Получение или создание подключения к БД (одно на все потоки)."""
        with self._db_lock:
            if self._conn is None:
                self._conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=30.0)
                self._apply_pragmas(self._conn)
            return self._conn

    def _apply_pragmas(self, conn: sqlite3.Connection) -> None:
        """Настройки производительности: после успешной инициализации и при повторном открытии."""
        if self.db_path != ":memory:":
            conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA temp_store=MEMORY;")
        conn.execute("PRAGMA cache_size=-16000;")

    def _schema_reject(self, version: int, detail: str) -> RuntimeError:
        return RuntimeError(
            f"Не удалось открыть кэш: неподдерживаемая схема БД '{self.db_path}' "
            f"(user_version={version}): {detail}. "
            "Автоматический сброс данных не выполняется; требуется явная миграция."
        )

    def _classify_db(self, conn: sqlite3.Connection) -> Tuple[str, int, Dict[str, str]]:
        """Строгая проверка известных схем без изменений БД."""
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if version not in (0, 1):
            raise self._schema_reject(version, f"поддерживаются версии 0 и 1, получена {version}")

        tables: Dict[str, str] = {}
        for obj_type, name, tbl_name, sql in conn.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master"
        ).fetchall():
            if obj_type == "table":
                allowed = _KNOWN_TABLE_DDL.get(name)
                if allowed is None:
                    raise self._schema_reject(version, f"неизвестная таблица '{name}'")
                stored = _normalize_ddl(sql)
                if stored not in allowed:
                    raise self._schema_reject(
                        version, f"таблица '{name}' не соответствует известной схеме"
                    )
                tables[name] = stored
            elif obj_type == "index":
                if sql is not None or tbl_name not in _KNOWN_TABLES:
                    raise self._schema_reject(version, f"неизвестный индекс '{name}'")
            else:
                raise self._schema_reject(version, f"неизвестный объект '{obj_type}' '{name}'")

        if not tables:
            return _ROUTE_EMPTY, version, tables

        if tables.get("chapters") == "CREATE TABLE " + _CHAPTERS_BODY_LEGACY:
            if version != 0:
                raise self._schema_reject(version, "устаревшая таблица chapters(html) помечена версией 1")
            if "novels" not in tables:
                raise self._schema_reject(version, "устаревшая схема без таблицы novels")
            if "images" in tables:
                raise self._schema_reject(version, "устаревшая схема с непредусмотренной таблицей images")
            return _ROUTE_LEGACY, version, tables
        return _ROUTE_MODERN, version, tables

    def _init_db(self):
        """Инициализация таблиц с безопасной миграцией legacy-схемы."""
        db_dir = os.path.dirname(self.db_path)
        if db_dir:
            os.makedirs(db_dir, exist_ok=True)
        with self._db_lock:
            self._migration_archive_path = None
            archive_path: Optional[str] = None
            committed = False
            conn: Optional[sqlite3.Connection] = None
            try:
                conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=30.0)
                try:
                    conn.execute("BEGIN DEFERRED")
                    route, version, tables = self._classify_db(conn)
                finally:
                    if conn.in_transaction:
                        conn.rollback()
                needs_changes = route != _ROUTE_MODERN or version < 1 or any(
                    t not in tables for t in _KNOWN_TABLES
                )
                if needs_changes:
                    conn.execute("BEGIN IMMEDIATE")
                    route, version, tables = self._classify_db(conn)
                    if route == _ROUTE_LEGACY:
                        archive_path = self._create_legacy_archive(conn)
                        conn.execute("DROP TABLE chapters")
                        self._create_tables(conn)
                        conn.execute("PRAGMA user_version = 1")
                    else:
                        self._create_tables(conn)
                        if version < 1:
                            conn.execute("PRAGMA user_version = 1")
                    conn.commit()
                    committed = True
                self._apply_pragmas(conn)
                self._conn = conn
                self._migration_archive_path = archive_path
                if archive_path:
                    logger.info(
                        "Миграция кэша завершена: старая БД сохранена в архиве %s", archive_path
                    )
                atexit.register(self.close)
            except BaseException:
                if archive_path:
                    if committed:
                        logger.error(
                            "Миграция кэша зафиксирована (v1), но инициализация завершилась "
                            "ошибкой после COMMIT; архив доступен: %s",
                            archive_path,
                        )
                    else:
                        logger.error(
                            "Миграция кэша отменена, исходная БД осталась без изменений; "
                            "архив доступен: %s",
                            archive_path,
                        )
                self._discard_failed_init(conn)
                raise

    def _discard_failed_init(self, conn: Optional[sqlite3.Connection]) -> None:
        """Освобождение ресурсов после неудачной инициализации, не маскируя исходную ошибку."""
        if conn is not None:
            try:
                if conn.in_transaction:
                    conn.rollback()
            except sqlite3.Error:
                pass
            try:
                conn.close()
            except sqlite3.Error:
                pass
        self._conn = None
        if self._owns_cache_dir and os.path.exists(self.cache_dir):
            shutil.rmtree(self.cache_dir, ignore_errors=True)

    def _create_tables(self, conn: sqlite3.Connection) -> None:
        """Создание отсутствующих известных таблиц (для существующих — без изменений)."""
        for body in (_CHAPTERS_BODY_MODERN, _NOVELS_BODY, _IMAGES_BODY):
            conn.execute(f"CREATE TABLE IF NOT EXISTS {body}")

    def _remove_unfinished_archive_files(self, reserved_path: Optional[str], tmp_path: Optional[str]) -> None:
        """Удаление только собственных незавершённых файлов архива."""
        candidates = []
        for base in (tmp_path, reserved_path):
            if base:
                candidates.extend(base + suffix for suffix in ("", "-journal", "-wal", "-shm"))
        for path in candidates:
            try:
                if os.path.exists(path):
                    os.remove(path)
            except OSError:
                pass

    def _backup_legacy_to_temp(self, db_file: str, tmp_path: str) -> None:
        """Копия БД через sqlite3.Connection.backup из отдельного read-only соединения."""
        src = sqlite3.connect(
            _sqlite_readonly_uri(db_file), uri=True, check_same_thread=False, timeout=30.0
        )
        with closing(src):
            dst = sqlite3.connect(tmp_path, check_same_thread=False, timeout=30.0)
            with closing(dst):
                src.backup(dst)
                dst.execute("PRAGMA journal_mode=DELETE")

    def _verify_legacy_archive(self, tmp_path: str, locked_conn: sqlite3.Connection) -> None:
        """Проверка копии до публикации: целостность, схема, версия и число записей."""
        with closing(
            sqlite3.connect(tmp_path, check_same_thread=False, timeout=30.0)
        ) as vconn:
            integrity = vconn.execute("PRAGMA integrity_check").fetchone()[0]
            if integrity != "ok":
                raise RuntimeError(f"копия не прошла проверку целостности: {integrity}")
            route, version, _tables = self._classify_db(vconn)
            if route != _ROUTE_LEGACY or version != 0:
                raise RuntimeError(f"копия имеет неожиданную схему (маршрут {route}, версия {version})")
            for table in ("chapters", "novels"):
                src_count = locked_conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                copy_count = vconn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                if src_count != copy_count:
                    raise RuntimeError(
                        f"копия не совпадает с источником по таблице '{table}': "
                        f"{copy_count} из {src_count} записей"
                    )

    def _create_legacy_archive(self, locked_conn: sqlite3.Connection) -> str:
        """Одноразовый самостоятельный SQLite-архив старой БД рядом с файлом БД."""
        db_file = os.path.abspath(self.db_path)
        db_dir = os.path.dirname(db_file) or "."
        fd, reserved_path = tempfile.mkstemp(prefix=_ARCHIVE_PREFIX, suffix=_ARCHIVE_SUFFIX, dir=db_dir)
        os.close(fd)
        published = False
        tmp_path: Optional[str] = None
        try:
            fd, tmp_path = tempfile.mkstemp(prefix=_ARCHIVE_PREFIX, suffix=".tmp", dir=db_dir)
            os.close(fd)
            self._backup_legacy_to_temp(db_file, tmp_path)
            self._verify_legacy_archive(tmp_path, locked_conn)
            os.replace(tmp_path, reserved_path)
            published = True
            tmp_path = None
            logger.info("Создан архив legacy-кэша %s (источник: %s)", reserved_path, db_file)
            return reserved_path
        finally:
            if not published:
                self._remove_unfinished_archive_files(reserved_path, tmp_path)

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
                SELECT c.novel_id, n.name
                FROM (SELECT DISTINCT novel_id FROM chapters) AS c
                LEFT JOIN novels AS n ON n.novel_id = c.novel_id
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
