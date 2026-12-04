"""The crystal index is the page a reader can open.

Claims live in their own index. A page can be full while that claim index is
empty, and search would then miss the crystal. This index follows the stored
page: its name, the names it already publishes, the short sketch, and the body.
"""

from __future__ import annotations

import json
import re
import sqlite3

import jieba

_UNSET = {"", "尚无来源", "暂无来源"}


def tokens(text: str) -> str:
    parts = [part for part in jieba.cut_for_search(text or "") if part.strip()]
    return " ".join(parts)


def readable_text(name: str, body: str, sketch: str) -> str:
    from rogmem.pages_md import strip_source_marks

    # 〔源 …〕 marks are addresses, not words a search should match.
    parts = [
        part.strip()
        for part in (name or "", strip_source_marks(sketch or ""), strip_source_marks(body or ""))
        if part and part.strip()
    ]
    return "\n".join(parts)


def published_labels(envelope_json: str, crystal_id: str = "") -> list[str]:
    """Names already used to open this page, besides the stored title."""
    labels: list[str] = []

    def add(raw: str) -> None:
        text = str(raw or "").strip()
        if text in _UNSET or text in labels:
            return
        labels.append(text)

    if crystal_id == "owner":
        add("记忆主人")
    try:
        envelope = json.loads(envelope_json or "{}")
    except json.JSONDecodeError:
        envelope = {}
    if not isinstance(envelope, dict):
        return labels
    raw_aliases = envelope.get("aliases")
    if isinstance(raw_aliases, str):
        raw_aliases = re.split(r"[、,，]", raw_aliases)
    if isinstance(raw_aliases, list):
        for item in raw_aliases:
            add(str(item))
    keys = envelope.get("keys") if isinstance(envelope.get("keys"), dict) else {}
    summary = envelope.get("summary") if isinstance(envelope.get("summary"), dict) else {}
    for bucket in (keys, summary):
        for key in ("真名", "别名"):
            raw = str(bucket.get(key) or "")
            if raw in _UNSET:
                continue
            for part in re.split(r"[、,，]", raw):
                add(part)
    return labels


def index_page(name: str, body: str, sketch: str, labels: list[str]) -> str:
    """Page text plus published names, so a search can land on an alias."""
    page = readable_text(name, body, sketch)
    extra = [label for label in labels if label and label not in page]
    if not extra:
        return page
    if not page:
        return "\n".join(extra)
    return page + "\n" + "\n".join(extra)


def excerpt(page: str, query: str, limit: int = 240) -> str:
    text = (page or "").strip()
    if len(text) <= limit:
        return text
    at = -1
    for part in jieba.cut_for_search(query or ""):
        piece = part.strip()
        if not piece:
            continue
        at = text.find(piece)
        if at >= 0:
            break
    if at < 0:
        return text[:limit].rstrip()
    start = max(0, at - 40)
    return text[start : start + limit].strip()


def _labels_for(con: sqlite3.Connection, crystal_id: str) -> list[str]:
    try:
        row = con.execute(
            "SELECT IFNULL(envelope_json,'') AS envelope_json FROM crystallizations WHERE id=?",
            (crystal_id,),
        ).fetchone()
    except sqlite3.OperationalError:
        return published_labels("", crystal_id)
    if row is None:
        return published_labels("", crystal_id)
    return published_labels(row["envelope_json"] or "", crystal_id)


def sync_crystal(
    con: sqlite3.Connection,
    crystal_id: str,
    name: str,
    body: str,
    sketch: str,
    status: str,
    labels: list[str] | None = None,
) -> None:
    try:
        con.execute("DELETE FROM fts_crystal WHERE crystal_id=?", (crystal_id,))
    except sqlite3.OperationalError:
        return
    if status != "active":
        return
    if labels is None:
        labels = _labels_for(con, crystal_id)
    page = index_page(name, body, sketch, labels)
    if not page:
        return
    con.execute("INSERT INTO fts_crystal(crystal_id, text) VALUES(?,?)", (crystal_id, tokens(page)))


def reindex_crystals(con: sqlite3.Connection) -> None:
    con.execute("DELETE FROM fts_crystal")
    rows = con.execute(
        """SELECT id, name, status, IFNULL(body_md,'') AS body_md, IFNULL(sketch_md,'') AS sketch_md,
                  IFNULL(envelope_json,'') AS envelope_json
           FROM crystallizations"""
    )
    for row in rows:
        sync_crystal(
            con,
            row["id"],
            row["name"] or "",
            row["body_md"] or "",
            row["sketch_md"] or "",
            row["status"] or "",
            published_labels(row["envelope_json"] or "", row["id"]),
        )
    # 段级索引不在这里全量重建：它只在口径升版或首次接入时重建一次（ensure_index_current），
    # 每次启动都重切段+逐段分词是纯开销。
