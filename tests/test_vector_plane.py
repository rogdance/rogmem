"""The ball's two directions come from the small matrix, and only once.

The graph is redrawn on every read. The two directions of an n×d matrix are the top two
eigenvectors of its smaller Gram — n×n while pages are fewer than the width, d×d once the
library outgrows a page vector. One reader solves that. The next reader of the same library
reuses it.
"""

from __future__ import annotations

import threading
import time

import numpy as np

from rogmem import engine


def _vectors(count=12, width=8):
    rng = np.random.default_rng(7)
    return [list(map(float, row)) for row in rng.normal(size=(count, width))]


def _reference(vectors):
    known = [i for i, vec in enumerate(vectors) if vec]
    width = min(len(vectors[i]) for i in known)
    matrix = np.array([vectors[i][:width] for i in known], dtype=float)
    matrix -= matrix.mean(axis=0)
    _, _, vt = np.linalg.svd(matrix, full_matrices=False)
    flat = matrix @ vt[:2].T
    scale = np.abs(flat).max(axis=0)
    scale[scale == 0] = 1.0
    return flat / scale


def test_the_big_singular_value_problem_is_not_solved(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the full singular value problem is back in the read path")

    monkeypatch.setattr(np.linalg, "svd", refuse)
    monkeypatch.setattr(engine, "_PLANE_KEY", None)
    plane = engine._vector_plane(_vectors())
    assert all(pair is not None for pair in plane)


def test_the_directions_are_the_ones_the_big_problem_gave(monkeypatch):
    vectors = _vectors()
    monkeypatch.setattr(engine, "_PLANE_KEY", None)
    plane = engine._vector_plane(vectors)
    reference = _reference(vectors)
    got = np.array([pair for pair in plane], dtype=float)
    assert np.allclose(np.abs(got), np.abs(reference), atol=1e-6)


def test_a_second_read_reuses_the_directions(monkeypatch):
    vectors = _vectors()
    monkeypatch.setattr(engine, "_PLANE_KEY", None)
    calls: list[int] = []
    real = np.linalg.eigh

    def counted(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(np.linalg, "eigh", counted)
    first = engine._vector_plane(vectors)
    second = engine._vector_plane(vectors)
    assert calls == [1]
    assert first == second


def test_a_changed_vector_redraws_the_directions(monkeypatch):
    vectors = _vectors()
    monkeypatch.setattr(engine, "_PLANE_KEY", None)
    engine._vector_plane(vectors)
    before = engine._PLANE_KEY
    moved = [list(vec) for vec in vectors]
    moved[0][0] = moved[0][0] + 1.0
    engine._vector_plane(moved)
    assert engine._PLANE_KEY != before


def test_a_new_page_is_not_answered_with_the_old_page_count(monkeypatch):
    """A page written between two reads makes the list longer. The solved rows still answer it."""
    vectors = _vectors(11, 8)
    monkeypatch.setattr(engine, "_PLANE_KEY", None)
    first = engine._vector_plane(vectors)
    assert len(first) == 11 and first[0] is not None
    grown = [None] + [list(vec) for vec in vectors]
    second = engine._vector_plane(grown)
    assert len(second) == 12
    assert second[0] is None
    assert second[1:] == first


def test_pages_without_a_vector_get_no_plane(monkeypatch):
    monkeypatch.setattr(engine, "_PLANE_KEY", None)
    assert engine._vector_plane([None, None, None, None]) == [None, None, None, None]
    assert engine._vector_plane([None, [0.0], None, [0.0]]) == [None, None, None, None]


def _shapes_seen(monkeypatch, vectors):
    seen: list[tuple[int, ...]] = []
    real = np.linalg.eigh
    monkeypatch.setattr(engine, "_PLANE_KEY", None)
    if hasattr(engine, "_PLANE_FLIGHT"):
        monkeypatch.setattr(engine, "_PLANE_FLIGHT", None)

    def counted(matrix, *args, **kwargs):
        seen.append(tuple(matrix.shape))
        return real(matrix, *args, **kwargs)

    monkeypatch.setattr(np.linalg, "eigh", counted)
    plane = engine._vector_plane(vectors)
    reference = _reference(vectors)
    got = np.array([pair for pair in plane], dtype=float)
    assert np.allclose(np.abs(got), np.abs(reference), atol=1e-5)
    return seen


def test_pages_past_the_width_solve_the_width(monkeypatch):
    """Once pages outnumber the width, the width Gram is the small problem."""
    assert _shapes_seen(monkeypatch, _vectors(count=40, width=6)) == [(6, 6)]


def test_fewer_pages_than_the_width_solve_the_page_gram(monkeypatch):
    assert _shapes_seen(monkeypatch, _vectors(count=5, width=16)) == [(5, 5)]


def test_two_readers_share_one_solve(monkeypatch):
    vectors = _vectors(count=24, width=5)
    monkeypatch.setattr(engine, "_PLANE_KEY", None)
    if hasattr(engine, "_PLANE_FLIGHT"):
        monkeypatch.setattr(engine, "_PLANE_FLIGHT", None)
    real = np.linalg.eigh
    state = {"calls": 0, "peak": 0, "inside": 0}
    guard = threading.Lock()

    def counted(matrix, *args, **kwargs):
        with guard:
            state["calls"] += 1
            state["inside"] += 1
            state["peak"] = max(state["peak"], state["inside"])
        try:
            time.sleep(0.2)
            return real(matrix, *args, **kwargs)
        finally:
            with guard:
                state["inside"] -= 1

    monkeypatch.setattr(np.linalg, "eigh", counted)
    errors: list[BaseException] = []

    def read():
        try:
            engine._vector_plane(vectors)
        except BaseException as exc:  # noqa: BLE001 - surface it in the parent
            errors.append(exc)

    threads = [threading.Thread(target=read) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=3)
    assert not errors
    assert all(not thread.is_alive() for thread in threads)
    assert state["calls"] == 1
    assert state["peak"] == 1


def _reset_plane(monkeypatch):
    monkeypatch.setattr(engine, "_PLANE_KEY", None)
    monkeypatch.setattr(engine, "_PLANE_KNOWN", ())
    monkeypatch.setattr(engine, "_PLANE_POINTS", [])
    monkeypatch.setattr(engine, "_PLANE_FLIGHT", None)


def _count_page_matrices(monkeypatch):
    built: list[tuple[int, ...]] = []
    real = np.array

    def counted(obj, *args, **kwargs):
        value = real(obj, *args, **kwargs)
        if getattr(value, "ndim", 0) == 2:
            built.append(tuple(value.shape))
        return value

    monkeypatch.setattr(np, "array", counted)
    return built


def test_a_cached_read_does_not_build_the_page_matrix(monkeypatch):
    """The second reader of the same library must not allocate the page×width matrix."""
    vectors = _vectors(count=30, width=4)
    _reset_plane(monkeypatch)
    built = _count_page_matrices(monkeypatch)
    engine._vector_plane(vectors)
    assert built == [(30, 4)]
    built.clear()
    engine._vector_plane(vectors)
    assert built == []


def test_a_waiting_reader_does_not_build_the_page_matrix(monkeypatch):
    """Readers who share an in-flight solve must not each build the page matrix."""
    vectors = _vectors(count=18, width=4)
    _reset_plane(monkeypatch)
    built = _count_page_matrices(monkeypatch)
    real = np.linalg.eigh
    entered = threading.Event()
    release = threading.Event()

    def slow(matrix, *args, **kwargs):
        entered.set()
        assert release.wait(timeout=3)
        return real(matrix, *args, **kwargs)

    monkeypatch.setattr(np.linalg, "eigh", slow)
    errors: list[BaseException] = []

    def read():
        try:
            engine._vector_plane(vectors)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    first = threading.Thread(target=read)
    second = threading.Thread(target=read)
    first.start()
    assert entered.wait(timeout=3)
    second.start()
    time.sleep(0.05)
    release.set()
    first.join(timeout=3)
    second.join(timeout=3)
    assert not errors
    assert not first.is_alive() and not second.is_alive()
    assert built == [(18, 4)]


def test_a_failed_solve_does_not_stick_later_readers(monkeypatch):
    """If the reader who is solving dies, the next read must still be able to solve."""
    vectors = _vectors(count=9, width=3)
    _reset_plane(monkeypatch)
    real = np.linalg.eigh
    state = {"fail": True}

    def flaky(matrix, *args, **kwargs):
        if state["fail"]:
            raise BaseException("solve failed")
        return real(matrix, *args, **kwargs)

    monkeypatch.setattr(np.linalg, "eigh", flaky)
    errors: list[BaseException] = []

    def read():
        try:
            engine._vector_plane(vectors)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=read, daemon=True) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=3)
    assert not any(thread.is_alive() for thread in threads)
    assert errors
    state["fail"] = False
    plane = engine._vector_plane(vectors)
    assert all(pair is not None for pair in plane)


def test_graph_read_does_not_use_the_shared_request_pool(tmp_path, monkeypatch):
    """The layout solve stays off the pool that also serves the other admin reads."""
    monkeypatch.setenv("ROGMEM_DATA", str(tmp_path))
    monkeypatch.setenv("ROGMEM_SCAN", str(tmp_path / "scan"))
    monkeypatch.setenv("ROGMEM_EMBED", "off")
    monkeypatch.setenv("ROGMEM_NO_PASSWORD", "1")
    engine.connect(tmp_path, tmp_path / "scan")
    seen: list[str] = []
    holder: dict[str, str] = {}

    def fake_graph():
        holder["thread"] = threading.current_thread().name
        return {"nodes": [], "edges": []}

    monkeypatch.setattr(engine, "graph", fake_graph)
    import asyncio

    real = asyncio.to_thread

    async def wrapped(fn, *args, **kwargs):
        seen.append(getattr(fn, "__name__", type(fn).__name__))
        return await real(fn, *args, **kwargs)

    monkeypatch.setattr(asyncio, "to_thread", wrapped)
    from starlette.testclient import TestClient
    from rogmem.app import build_app

    response = TestClient(build_app()).get("/admin/api/graph")
    assert response.status_code == 200
    assert response.json() == {"nodes": [], "edges": []}
    assert "graph" not in seen
    assert holder["thread"].startswith("rogmem-graph")
