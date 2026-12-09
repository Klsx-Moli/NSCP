"""Pruebas de la cache de resumenes: claves, cotas, corrupcion y concurrencia."""

import os
import sqlite3
import sys
import threading

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from compaction_summary_cache import (  # noqa: E402
    CachingSummarizer,
    SummaryCache,
    SummaryCacheError,
    cache_key,
)
from context_compactor import TurnView  # noqa: E402


def turns(*pairs):
    return [TurnView(role, content) for role, content in pairs]


def test_key_is_stable_and_content_sensitive():
    a = turns(("user", "hola"), ("assistant", "mundo"))
    b = turns(("user", "hola"), ("assistant", "mundo"))
    c = turns(("user", "hola"), ("assistant", "mund0"))
    k1 = cache_key(a, level="safe", model="m")
    assert k1 == cache_key(b, level="safe", model="m")
    assert len(k1) == 64
    assert k1 != cache_key(c, level="safe", model="m")
    assert k1 != cache_key(a, level="aggressive", model="m")
    assert k1 != cache_key(a, level="safe", model="otro")
    assert k1 != cache_key(a, level="safe", model="m", prompt_version="summarizer/v2")


def test_key_rejects_invalid_turns():
    with pytest.raises(SummaryCacheError):
        cache_key([{"role": "user"}], level="safe", model="m")
    with pytest.raises(SummaryCacheError):
        cache_key([{"role": "user", "content": "x"}], level="", model="m")


def test_key_accepts_dicts():
    k1 = cache_key([{"role": "user", "content": "x"}], level="safe", model="m")
    k2 = cache_key(turns(("user", "x")), level="safe", model="m")
    assert k1 == k2


def test_get_put_roundtrip_and_stats():
    cache = SummaryCache()
    key = "a" * 64
    assert cache.get(key) is None
    assert cache.put(key, "RESUMEN") is True
    assert cache.get(key) == "RESUMEN"
    stats = cache.stats()
    assert stats["entries"] == 1 and stats["hits"] == 1 and stats["misses"] == 1
    cache.close()


def test_put_rejects_empty_and_oversized():
    cache = SummaryCache(max_chars=100)
    assert cache.put("b" * 64, "   ") is False
    assert cache.put("c" * 64, "x" * 101) is False
    assert cache.stats()["rejects"] == 2
    assert cache.size() == 0
    cache.close()


def test_invalid_key_length_rejected():
    cache = SummaryCache()
    with pytest.raises(SummaryCacheError):
        cache.put("short", "x")
    cache.close()


def test_lru_pruning_bounds_entries():
    cache = SummaryCache(max_entries=3)
    for i in range(6):
        assert cache.put(f"{i:064d}", f"resumen {i}", now=1000 + i)
    assert cache.size() == 3
    assert cache.get(f"{5:064d}") == "resumen 5"
    assert cache.get(f"{0:064d}") is None
    cache.close()


def test_persistence_between_instances(tmp_path):
    path = str(tmp_path / "cache.db")
    key = "d" * 64
    first = SummaryCache(path)
    first.put(key, "persistente")
    first.close()
    second = SummaryCache(path)
    try:
        assert second.get(key) == "persistente"
        assert second.stats()["entries"] == 1
    finally:
        second.close()


def test_corrupt_database_is_quarantined(tmp_path):
    path = tmp_path / "cache.db"
    path.write_bytes(b"esto no es sqlite" * 10)
    cache = SummaryCache(str(path))
    try:
        assert cache.quarantined and os.path.exists(cache.quarantined)
        assert cache.size() == 0
        assert cache.put("e" * 64, "nuevo") is True
    finally:
        cache.close()


def test_symlink_path_rejected(tmp_path):
    target = tmp_path / "real.db"
    target.write_text("")
    link = tmp_path / "link.db"
    link.symlink_to(target)
    with pytest.raises(SummaryCacheError):
        SummaryCache(str(link))


def test_sqlite_errors_surface_as_database_error(tmp_path):
    cache = SummaryCache(str(tmp_path / "c.db"))
    cache.close()
    with pytest.raises(sqlite3.ProgrammingError):
        cache.get("f" * 64)


def test_caching_summarizer_counts_hits_and_misses():
    cache = SummaryCache()
    calls = []

    def summarizer(items):
        calls.append(len(items))
        return "RESUMEN " + str(len(items))

    cached = CachingSummarizer(summarizer, cache, level="safe", model="m")
    items = turns(("user", "uno"), ("assistant", "dos"))
    assert cached(items) == "RESUMEN 2"
    assert cached(items) == "RESUMEN 2"
    assert calls == [2]
    stats = cached.stats()
    assert stats["hits"] == 1 and stats["misses"] == 1 and stats["calls"] == 2
    cache.close()


def test_caching_summarizer_survives_cache_errors():
    class Broken:
        def get(self, key, **_):
            raise sqlite3.OperationalError("boom")

        def put(self, key, value, **_):
            raise sqlite3.OperationalError("boom")

        def stats(self):
            return {}

    cached = CachingSummarizer(lambda items: "RESUMEN", Broken(), level="safe", model="m")
    assert cached(turns(("user", "x"))) == "RESUMEN"
    assert cached.stats()["errors"] == 2


def test_concurrent_access_is_consistent(tmp_path):
    # Capacidad por encima del total de claves: aqui se mide consistencia entre
    # hilos, no desalojo (el desalojo se prueba en test_lru_pruning_bounds_entries).
    cache = SummaryCache(str(tmp_path / "shared.db"), max_entries=400)
    errors = []

    def worker(index):
        try:
            for i in range(25):
                key = f"{index * 100 + i:064d}"
                cache.put(key, f"r{index}-{i}")
                assert cache.get(key) == f"r{index}-{i}"
        except Exception as exc:  # pragma: no cover - diagnostico
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    try:
        assert not errors
        assert cache.size() == 150
    finally:
        cache.close()
