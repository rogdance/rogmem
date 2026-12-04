"""列表页的合计从维护好的计数里读，不再按状态把队列表或资料表扫一遍又一遍。"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

NOW = datetime(2026, 11, 15, 4, 30, tzinfo=timezone.utc)
# 旧的队列页：四个状态各一次带 JOIN 的 COUNT/SUM，再加未封口小时的 GROUP BY。
LEGACY_QUEUE_AGGREGATES = 4 + 1


def _open(tmp_path, monkeypatch):
    monkeypatch.setenv("ROGMEM_DATA", str(tmp_path))
    monkeypatch.setenv("ROGMEM_SCAN", str(tmp_path / "scan"))
    monkeypatch.setenv("ROGMEM_NO_PASSWORD", "1")
    monkeypatch.setenv("ROGMEM_EMBED", "off")
    monkeypatch.setenv("ROGMEM_SKIP_SCHEDULER", "1")
    from rogmem import engine

    engine.connect(tmp_path, tmp_path / "scan")
    engine.set_embed_mode("off")
    return engine


def _put_queue(engine, sid: str, state: str, when: str, body: str, *, kind: str = "file"):
    engine.db().execute(
        """INSERT INTO sources(id,kind,ingested_at,content_hash,body,status,lane,pair_ready,filename,pipeline)
           VALUES(?,?,?,?,?,'已向量化待萃取','p1',1,?, '解析:ok~向量:ok')""",
        (sid, kind, when, sid, body, f"{sid}.md"),
    )
    engine.db().execute(
        """INSERT INTO queue(source_id,lane,state,attempts,enqueued_at,started_at,finished_at)
           VALUES(?,?,?,0,?,?,?)""",
        (sid, "p1", state, when, when if state in {"leased", "done"} else None, when if state == "done" else None),
    )
    engine.db().commit()


def _compact(sql: str) -> str:
    return " ".join(sql.split()).lower()


def _trace(con):
    seen: list[str] = []
    con.set_trace_callback(lambda sql: seen.append(_compact(sql)))
    return seen


def _queue_fact_aggregates(sqls: list[str]) -> list[str]:
    """合计语句打在 queue 事实表上。计数表上的读取不算。"""

    found = []
    for sql in sqls:
        if "queue_live_tally" in sql or "queue_done_bucket" in sql or "queue_done_seal" in sql:
            continue
        if " from queue" not in sql:
            continue
        if "count(" in sql or "sum(" in sql or "group by" in sql:
            found.append(sql)
    return found


def _source_counts(sqls: list[str]) -> list[str]:
    return [sql for sql in sqls if "count(" in sql and "sources" in sql and "source_tab_tally" not in sql]


def _source_facet_scans(sqls: list[str]) -> list[str]:
    found = []
    for sql in sqls:
        if " from sources" not in sql and "sources s" not in sql:
            continue
        if "distinct" in sql or "group by" in sql:
            found.append(sql)
    return found


def _legacy_queue_totals(con) -> None:
    """请求路径上原来的四次状态合计，用来和现在的读法比代价。"""

    joined = "FROM queue q LEFT JOIN source_cards c ON c.id = q.source_id"
    for state in ("queued", "leased", "failed"):
        con.execute(f"SELECT COUNT(*), SUM(COALESCE(c.body_chars, 0)) {joined} WHERE q.state = ?", (state,)).fetchone()
    con.execute(
        f"""SELECT COUNT(*), SUM(COALESCE(c.body_chars, 0)) {joined}
            WHERE q.state NOT IN ('queued', 'leased', 'failed', 'done')"""
    ).fetchone()


def test_queue_page_reads_a_tally_instead_of_rescanning_each_state(tmp_path, monkeypatch):
    engine = _open(tmp_path, monkeypatch)
    from rogmem.queue_board import _series_scan, list_view, view

    start = NOW - timedelta(hours=24)
    # 窗口起点落在小时中间：这一小时里、窗口外的完成不能算进 24 小时。
    _put_queue(engine, "窗外", "done", (start - timedelta(minutes=20)).isoformat(), "窗外的正文")
    _put_queue(engine, "窗内旧", "done", (start + timedelta(minutes=10)).isoformat(), "窗内旧")
    _put_queue(engine, "窗内新", "done", (NOW - timedelta(minutes=15)).isoformat(), "窗内新的一段")
    # 当前小时里、此刻之后的完成不属于这个窗口。
    _put_queue(engine, "未来", "done", (NOW + timedelta(minutes=10)).isoformat(), "还没到的完成")
    _put_queue(engine, "排队", "queued", NOW.isoformat(), "还在排队的句子")
    _put_queue(engine, "在途", "leased", NOW.isoformat(), "在途")
    _put_queue(engine, "失败", "failed", NOW.isoformat(), "失败了")
    _put_queue(engine, "其它", "paused", NOW.isoformat(), "停着")

    board = view("24h", "all", 1, NOW, sync=False)
    con = engine.db()
    con.execute("BEGIN")
    try:
        from rogmem.cost import span_bounds

        window, grain = span_bounds("24h", NOW, None)
        scanned, _tasks, _chars = _series_scan(con, "24h", window, NOW, grain)
    finally:
        con.rollback()
    assert [(item["tasks"], item["chars"]) for item in board["series"]] == [
        (item["tasks"], item["chars"]) for item in scanned
    ]
    assert board["summary"]["queued_tasks"] == 1
    assert board["summary"]["queued_chars"] == len("还在排队的句子")
    assert board["summary"]["running"] == 1
    assert board["summary"]["stopped"] == 1
    assert board["counts"]["all"] == board["summary"]["done_tasks"] + 4
    listed = list_view("24h", "all", 1, NOW)
    assert listed["counts"] == board["counts"]

    seen = _trace(con)
    again = view("24h", "all", 1, NOW, sync=False)
    list_view("24h", "all", 1, NOW)
    con.set_trace_callback(None)
    assert again["summary"]["done_tasks"] == board["summary"]["done_tasks"]
    aggregates = _queue_fact_aggregates(seen)
    assert len(aggregates) < LEGACY_QUEUE_AGGREGATES
    assert all("finished_jd" in sql for sql in aggregates)

    engine.db().execute(
        "UPDATE queue SET state='done', finished_at=? WHERE source_id=?",
        ((NOW - timedelta(minutes=5)).isoformat(), "排队"),
    )
    engine.db().commit()
    moved = view("24h", "all", 1, NOW, sync=False)
    assert moved["summary"]["queued_tasks"] == 0
    assert moved["summary"]["done_tasks"] == board["summary"]["done_tasks"] + 1

    # 合成一批足够大的队列，让「四次全表合计」的代价盖过读一页的开销。
    for index in range(800):
        moment = (NOW - timedelta(hours=2, minutes=index % 50)).isoformat()
        _put_queue(engine, f"批量{index}", "done" if index % 5 else "queued", moment, f"批量正文{index}")
    from rogmem.cost import span_bounds
    from rogmem.queue_board import _account_done, _live_line_totals

    window, _grain = span_bounds("24h", NOW, None)
    legacy_seen = _trace(con)
    started = time.perf_counter()
    for _ in range(30):
        _legacy_queue_totals(con)
        con.execute(
            """SELECT COUNT(*), SUM(COALESCE(c.body_chars, 0))
               FROM queue q LEFT JOIN source_cards c ON c.id = q.source_id
               WHERE q.state = 'done'
               GROUP BY q.state"""
        ).fetchone()
    legacy_elapsed = time.perf_counter() - started
    con.set_trace_callback(None)
    product_seen = _trace(con)
    started = time.perf_counter()
    for _ in range(30):
        _live_line_totals(con)
        _account_done(con, "24h", window, NOW)
    product_elapsed = time.perf_counter() - started
    con.set_trace_callback(None)
    assert len(_queue_fact_aggregates(product_seen)) < len(_queue_fact_aggregates(legacy_seen))
    assert product_elapsed < legacy_elapsed


def test_source_list_total_is_maintained_and_facets_scan_once(tmp_path, monkeypatch):
    engine = _open(tmp_path, monkeypatch)
    for index in range(800):
        kind = "file" if index % 2 else "user"
        engine.db().execute(
            """INSERT INTO sources(id,kind,ingested_at,content_hash,body,status,lane,device_name,agent_name,project_ref,filename)
               VALUES(?,?,?,?,?,'已萃取','p1',?,?,?,?)""",
            (
                f"s{index}",
                kind,
                f"2026-04-{(index // 60) + 1:02d}T00:{index % 60:02d}:00+00:00",
                f"h{index}",
                f"正文{index}",
                "书房" if index % 3 == 0 else "",
                "甲" if index % 3 == 0 else "",
                "工程甲" if index % 5 == 0 else "",
                f"文件{index}.md" if kind == "file" else "",
            ),
        )
    engine.db().commit()

    con = engine.db()
    seen = _trace(con)
    listed = engine.list_sources("session")
    probe = engine.source_latest_probe("session")
    con.set_trace_callback(None)
    assert listed["total"] == 400
    assert probe["total"] == 400
    assert _source_counts(seen) == []

    engine.db().execute(
        """INSERT INTO sources(id,kind,ingested_at,content_hash,body,status,lane)
           VALUES('extra','user','2026-05-01T00:00:00+00:00','hx','多一条','已萃取','p1')"""
    )
    engine.db().commit()
    seen = _trace(con)
    assert engine.list_sources("session")["total"] == 401
    assert engine.list_sources("file")["total"] == 400
    assert engine.source_latest_probe("file")["total"] == 400
    con.set_trace_callback(None)
    assert _source_counts(seen) == []

    narrowed = engine.list_sources("session", query="正文0")
    assert narrowed["total"] == 1

    seen = _trace(con)
    facets = engine.source_facets("session")
    con.set_trace_callback(None)
    assert facets["kinds"] == ["user"]
    assert "书房" in facets["devices"]
    assert "甲" in facets["agents"]
    assert "工程甲" in facets["projects"]
    assert facets["statuses"]
    scans = _source_facet_scans(seen)
    assert len(scans) == 1

    joined = "FROM sources s LEFT JOIN agents a ON a.id = s.agent_id WHERE s.kind != 'file'"
    legacy_seen = _trace(con)
    for expression in ("s.kind", "s.device_name", "s.agent_name", "s.project_ref", "s.status"):
        con.execute(f"SELECT DISTINCT {expression} {joined}").fetchall()
    con.execute(f"SELECT COUNT(*) {joined}").fetchone()
    con.set_trace_callback(None)
    product_seen = _trace(con)
    con.execute("SELECT n FROM source_tab_tally WHERE tab='session'").fetchone()
    engine.source_facets("session")
    con.set_trace_callback(None)
    legacy_reads = _source_counts(legacy_seen) + _source_facet_scans(legacy_seen)
    product_reads = _source_counts(product_seen) + _source_facet_scans(product_seen)
    assert len(product_reads) < len(legacy_reads)
    # 次数已经少了。代价只比合计本身：维护好的一行，对着原来那次带 JOIN 的 COUNT。
    started = time.perf_counter()
    for _ in range(400):
        con.execute(f"SELECT COUNT(*) {joined}").fetchone()
    legacy_elapsed = time.perf_counter() - started
    started = time.perf_counter()
    for _ in range(400):
        con.execute("SELECT n FROM source_tab_tally WHERE tab='session'").fetchone()
    product_elapsed = time.perf_counter() - started
    assert product_elapsed < legacy_elapsed
