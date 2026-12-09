"""Cache content-addressed de resumenes de compactacion (SQLite, solo stdlib).

Motivo: `/api/chat` de Ollama es stateless; el cliente reenvia la historia
completa en cada turno. Sin cache, el mismo bloque intermedio se resume en cada
peticion (una generacion extra del modelo local cada vez). La clave es el hash
de (esquema, nivel, identidad del resumidor, rol+contenido de cada turno): si el
bloque cambia en un solo caracter, la clave cambia y se vuelve a resumir.

Garantias:

- Solo se almacenan cadenas de resumen; el historial original nunca se escribe.
- Entradas acotadas por tamano (`max_chars`) y por numero (`max_entries`, LRU).
- `get` no inventa: devuelve None en fallo o ausencia; el llamador decide.
- Escrituras en transaccion propia con `busy_timeout`; seguro entre hilos.
- API abierta con base corrupta: se cuarentena el archivo y se empieza vacio
  (`quarantined` en `stats()`), nunca se propaga como exito silencioso.

No es una cache de respuestas del modelo ni de tokens exactos.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time

SCHEMA = "neuroprompt/compaction-summary-cache/v1"
DEFAULT_MAX_ENTRIES = 2048
DEFAULT_MAX_CHARS = 8000
DEFAULT_BUSY_TIMEOUT_MS = 2000


class SummaryCacheError(ValueError):
    """Configuracion o uso invalido de la cache."""


def cache_key(turns, *, level, model, prompt_version="summarizer/v1", salt=""):
    """Clave estable: mismo contenido + mismo resumidor => misma clave.

    `turns` acepta objetos con `.role` y `.content` (TurnView) o dicts.
    """
    if not isinstance(level, str) or not level:
        raise SummaryCacheError("level debe ser una cadena no vacia")
    if not isinstance(model, str):
        raise SummaryCacheError("model debe ser una cadena")
    digest = hashlib.sha256()
    digest.update(SCHEMA.encode("utf-8"))
    for part in (level, model, prompt_version, str(salt)):
        digest.update(b"\x00")
        digest.update(part.encode("utf-8"))
    for turn in turns:
        role = getattr(turn, "role", None)
        content = getattr(turn, "content", None)
        if role is None and isinstance(turn, dict):
            role, content = turn.get("role"), turn.get("content")
        if not isinstance(role, str) or not isinstance(content, str):
            raise SummaryCacheError("turno invalido para la clave de cache")
        digest.update(b"\x1e")
        digest.update(role.encode("utf-8"))
        digest.update(b"\x1f")
        digest.update(content.encode("utf-8"))
    return digest.hexdigest()


class SummaryCache:
    """Cache SQLite acotada de resumenes. `path=None` usa memoria."""

    def __init__(self, path=None, *, max_entries=DEFAULT_MAX_ENTRIES,
                 max_chars=DEFAULT_MAX_CHARS, busy_timeout_ms=DEFAULT_BUSY_TIMEOUT_MS):
        if type(max_entries) is not int or max_entries <= 0:
            raise SummaryCacheError("max_entries debe ser un entero positivo")
        if type(max_chars) is not int or max_chars < 64:
            raise SummaryCacheError("max_chars debe ser un entero >= 64")
        self.path = path
        self.max_entries = max_entries
        self.max_chars = max_chars
        self.busy_timeout_ms = int(busy_timeout_ms)
        self._lock = threading.RLock()
        self._hits = 0
        self._misses = 0
        self._stores = 0
        self._rejects = 0
        self.quarantined = None
        self._conn = self._open()

    # -- gestion del archivo ------------------------------------------------
    def _open(self):
        if self.path:
            parent = os.path.dirname(os.path.abspath(self.path))
            if parent:
                os.makedirs(parent, exist_ok=True)
            if os.path.islink(self.path):
                raise SummaryCacheError("la cache no puede ser un enlace simbolico")
        conn = None
        try:
            conn = self._connect()
            self._init_schema(conn)
        except sqlite3.DatabaseError:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
            if not self.path:
                raise
            self.quarantined = f"{self.path}.corrupt-{int(time.time())}"
            os.replace(self.path, self.quarantined)
            for suffix in ("-wal", "-shm"):
                stale = self.path + suffix
                if os.path.exists(stale):
                    os.replace(stale, self.quarantined + suffix)
            conn = self._connect()
            self._init_schema(conn)
        return conn

    def _connect(self):
        conn = sqlite3.connect(self.path or ":memory:", timeout=self.busy_timeout_ms / 1000,
                               check_same_thread=False)
        conn.execute(f"PRAGMA busy_timeout = {self.busy_timeout_ms}")
        if self.path:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
        return conn

    @staticmethod
    def _init_schema(conn):
        conn.execute(
            "CREATE TABLE IF NOT EXISTS summaries ("
            " key TEXT PRIMARY KEY,"
            " summary TEXT NOT NULL,"
            " chars INTEGER NOT NULL,"
            " created REAL NOT NULL,"
            " last_used REAL NOT NULL,"
            " hits INTEGER NOT NULL DEFAULT 0)"
        )
        conn.execute("CREATE INDEX IF NOT EXISTS summaries_last_used ON summaries(last_used)")
        conn.commit()

    # -- operaciones --------------------------------------------------------
    def get(self, key, *, now=None):
        """Devuelve el resumen o None. Nunca lanza por contenido ausente."""
        with self._lock:
            now = time.time() if now is None else now
            row = self._conn.execute("SELECT summary FROM summaries WHERE key = ?",
                                     (key,)).fetchone()
            if row is None:
                self._misses += 1
                return None
            self._conn.execute(
                "UPDATE summaries SET last_used = ?, hits = hits + 1 WHERE key = ?", (now, key))
            self._conn.commit()
            self._hits += 1
            return row[0]

    def put(self, key, summary, *, now=None):
        """Guarda el resumen. Devuelve False si se rechaza (vacio o demasiado largo)."""
        if not isinstance(key, str) or len(key) != 64:
            raise SummaryCacheError("clave de cache invalida")
        if not isinstance(summary, str) or not summary.strip():
            self._rejects += 1
            return False
        if len(summary) > self.max_chars:
            self._rejects += 1
            return False
        now = time.time() if now is None else now
        with self._lock:
            self._conn.execute(
                "INSERT INTO summaries(key, summary, chars, created, last_used, hits)"
                " VALUES(?,?,?,?,?,0) ON CONFLICT(key) DO UPDATE SET"
                " summary = excluded.summary, chars = excluded.chars,"
                " last_used = excluded.last_used",
                (key, summary, len(summary), now, now))
            self._conn.commit()
            self._stores += 1
            self._prune_locked()
            return True

    def _prune_locked(self):
        count = self._conn.execute("SELECT COUNT(*) FROM summaries").fetchone()[0]
        excess = count - self.max_entries
        if excess > 0:
            self._conn.execute(
                "DELETE FROM summaries WHERE key IN ("
                " SELECT key FROM summaries ORDER BY last_used ASC LIMIT ?)", (excess,))
            self._conn.commit()

    def prune(self):
        with self._lock:
            self._prune_locked()

    def size(self):
        with self._lock:
            return self._conn.execute("SELECT COUNT(*) FROM summaries").fetchone()[0]

    def stats(self):
        with self._lock:
            return {"schema": SCHEMA, "path": self.path, "entries": self.size(),
                    "max_entries": self.max_entries, "max_chars": self.max_chars,
                    "hits": self._hits, "misses": self._misses,
                    "stores": self._stores, "rejects": self._rejects,
                    "quarantined": self.quarantined}

    def close(self):
        with self._lock:
            try:
                self._conn.commit()
            finally:
                self._conn.close()


class CachingSummarizer:
    """Envuelve un resumidor con cache. La firma publica es `__call__(turns)`.

    Un fallo de cache nunca rompe la compactacion: se resume igual y se cuenta
    el error (`errors`). `stats` expone hits/misses/calls de esta instancia.
    """

    def __init__(self, summarizer, cache, *, level, model, prompt_version="summarizer/v1",
                 salt=""):
        if not callable(summarizer):
            raise SummaryCacheError("summarizer debe ser invocable")
        if cache is None:
            raise SummaryCacheError("cache requerida")
        self.summarizer = summarizer
        self.cache = cache
        self.level = level
        self.model = model
        self.prompt_version = prompt_version
        self.salt = salt
        self.calls = 0
        self.hits = 0
        self.misses = 0
        self.errors = 0

    def __call__(self, turns):
        self.calls += 1
        try:
            key = cache_key(turns, level=self.level, model=self.model,
                            prompt_version=self.prompt_version, salt=self.salt)
        except SummaryCacheError:
            self.errors += 1
            return self.summarizer(turns)
        try:
            cached = self.cache.get(key)
        except (sqlite3.Error, SummaryCacheError, OSError):
            self.errors += 1
            cached = None
        if cached is not None:
            self.hits += 1
            return cached
        self.misses += 1
        summary = self.summarizer(turns)
        try:
            self.cache.put(key, summary)
        except (sqlite3.Error, SummaryCacheError, OSError):
            self.errors += 1
        return summary

    def stats(self):
        return {"calls": self.calls, "hits": self.hits, "misses": self.misses,
                "errors": self.errors, "cache": self.cache.stats()}


def summarizer_fingerprint(model, prompt_version="summarizer/v1"):
    """Identidad legible para el informe (nunca la clave)."""
    return json.dumps({"model": model, "prompt_version": prompt_version}, sort_keys=True)
