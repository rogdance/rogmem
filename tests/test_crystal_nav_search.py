"""结晶导航搜索：篇名、别名、速写和正文走已有结晶索引，结果带稳定 id。"""

from __future__ import annotations

from rogmem.crystal_store import CrystalStore, ThinCrystal
from rogmem.ui import crystal_page


def _open(tmp_path, monkeypatch):
    monkeypatch.setenv("ROGMEM_DATA", str(tmp_path))
    monkeypatch.setenv("ROGMEM_SCAN", str(tmp_path / "scan"))
    monkeypatch.setenv("ROGMEM_NO_PASSWORD", "1")
    monkeypatch.setenv("ROGMEM_EMBED", "off")
    monkeypatch.delenv("ROGMEM_LLM_BASE", raising=False)
    from rogmem import engine

    engine.connect(tmp_path, tmp_path / "scan")
    engine.set_embed_mode("off")
    return engine


def _put(engine, **kwargs):
    kwargs.setdefault("revision", 0)
    kwargs.setdefault("status", "active")
    CrystalStore(engine.db()).put(ThinCrystal(**kwargs))


def test_blank_query_does_not_touch_the_index(tmp_path, monkeypatch):
    engine = _open(tmp_path, monkeypatch)

    def boom():
        raise AssertionError("空查询不该读库")

    monkeypatch.setattr(engine, "db", boom)
    assert engine.crystal_nav_search("   ") == {"items": []}


def test_nav_search_matches_name_alias_sketch_and_body(tmp_path, monkeypatch):
    engine = _open(tmp_path, monkeypatch)
    _put(engine, id="by-name", type="概念", name="北港灯塔", body_md="正文没有检索词。")
    _put(
        engine,
        id="by-alias",
        type="概念",
        name="航标页",
        aliases=["雾季航标"],
        body_md="正文只写如何指路，没有别名那几个字。",
    )
    _put(engine, id="by-sketch", type="概念", name="速写页", sketch_md="速写里有 NAVSKETCHMARK。", body_md="速写页正文。")
    _put(engine, id="by-body", type="概念", name="正文页", body_md="段落中间出现 NAVBODYMARK 然后结束。")
    _put(engine, id="withdrawn", type="概念", name="已撤回灯塔", status="rejected", body_md="NAVBODYMARK 不该出现。")

    by_name = engine.crystal_nav_search("北港灯塔")["items"]
    assert [item["id"] for item in by_name] == ["by-name"]
    assert by_name[0]["name"] == "北港灯塔"

    by_alias = engine.crystal_nav_search("雾季航标")["items"]
    assert [item["id"] for item in by_alias] == ["by-alias"]
    assert "雾季航标" in by_alias[0]["excerpt"]

    by_sketch = engine.crystal_nav_search("NAVSKETCHMARK")["items"]
    assert [item["id"] for item in by_sketch] == ["by-sketch"]
    assert "NAVSKETCHMARK" in by_sketch[0]["excerpt"]

    by_body = engine.crystal_nav_search("NAVBODYMARK")["items"]
    assert [item["id"] for item in by_body] == ["by-body"]
    assert "NAVBODYMARK" in by_body[0]["excerpt"]
    assert "\n" not in by_body[0]["excerpt"]


def test_nav_search_uses_the_crystal_index_not_a_body_scan(tmp_path, monkeypatch):
    engine = _open(tmp_path, monkeypatch)
    _put(engine, id="lamp", type="概念", name="灯塔", body_md="正文里有 ONLYINDEXMARK。")
    engine.db().execute("DELETE FROM fts_crystal WHERE crystal_id=?", ("lamp",))
    engine.db().commit()
    assert engine.crystal_nav_search("ONLYINDEXMARK")["items"] == []


def test_nav_search_api_returns_stable_ids(tmp_path, monkeypatch):
    engine = _open(tmp_path, monkeypatch)
    _put(engine, id="lamp-page", type="概念", name="北港灯塔", body_md="APIHARBORMARK 在正文。")
    from starlette.testclient import TestClient
    from rogmem.app import mcp

    client = TestClient(mcp.streamable_http_app())
    blank = client.get("/admin/api/crystals/search", params={"q": "  "})
    assert blank.status_code == 200
    assert blank.json() == {"items": []}
    found = client.get("/admin/api/crystals/search", params={"q": "APIHARBORMARK"})
    assert found.status_code == 200
    assert found.json()["items"] == [
        {"id": "lamp-page", "name": "北港灯塔", "excerpt": found.json()["items"][0]["excerpt"]}
    ]
    assert "APIHARBORMARK" in found.json()["items"][0]["excerpt"]


def _detail() -> dict:
    return {
        "id": "c1",
        "type": "人物",
        "name": "云岚甲",
        "status": "active",
        "status_label": "活跃",
        "summary": {},
        "chapters": {},
        "field_marks": {},
        "chapter_marks": {},
        "lede": [],
        "chains": {},
        "body_md": "# 云岚甲\n\n正文留在中间。\n",
        "sketch_md": "",
    }


def test_nav_search_controls_sit_in_the_title_row():
    html = crystal_page(_detail(), [], [{"id": "c1", "name": "云岚甲"}], "", "active")
    head = html.split("class='nav-head'", 1)[1].split("id='crystal-nav-body'", 1)[0]
    assert head.index("结晶导航") < head.index("id='crystal-nav-search'") < head.index("id='crystal-nav-fold'")
    assert "aria-label='搜索结晶'" in head
    assert ">搜索</button>" in head
    assert "id='crystal-nav-cancel'" in head
    assert ">取消</button>" in head
    assert "id='crystal-nav-find'" in head
    column = html.split("<div class='wiki-main'>", 1)[1].split("<article class='wiki-article'>", 1)[0]
    assert column.index("id='crystal-search-back'") < column.index("云岚甲")
    assert ">返回</button>" in column
    script = html.split("id='crystal-nav-find'", 1)[1]
    assert "300" in script
    assert "/admin/api/crystals/search?q=" in script
    assert "if (!text) return;" in script
    assert "rogmem-crystal-nav-search" in script
    assert "crystal-search-back" in script
    assert "没有找到结晶。" in script
