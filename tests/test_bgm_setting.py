"""背景音乐开关存在服务端 settings，各端打开以这一份为准。

播放位置仍留在本页会话里。开或关不再只靠浏览器 localStorage。
"""

from __future__ import annotations

from starlette.testclient import TestClient


def _open(tmp_path, monkeypatch):
    monkeypatch.setenv("ROGMEM_DATA", str(tmp_path))
    monkeypatch.setenv("ROGMEM_SCAN", str(tmp_path / "scan"))
    monkeypatch.setenv("ROGMEM_EMBED", "off")
    monkeypatch.setenv("ROGMEM_NO_PASSWORD", "1")
    from rogmem import engine

    engine.connect(tmp_path, tmp_path / "scan")
    return engine


def _client(tmp_path, monkeypatch):
    engine = _open(tmp_path, monkeypatch)
    from rogmem.app import build_app

    return engine, TestClient(build_app())


def _audio_script(html: str) -> str:
    start = html.index('id="rogmem-graph-bgm"')
    return html[start:]


def test_default_is_on(tmp_path, monkeypatch):
    engine = _open(tmp_path, monkeypatch)
    assert engine.bgm_enabled() is True
    assert engine.basic_config()["bgm"] == "1"
    assert engine.get_setting("bgm") == ""


def test_save_basic_turns_bgm_off_and_back_on(tmp_path, monkeypatch):
    engine = _open(tmp_path, monkeypatch)
    off = engine.save_basic({"bgm": "0"})
    assert off["ok"] is True
    assert off["config"]["bgm"] == "0"
    assert engine.bgm_enabled() is False
    assert engine.get_setting("bgm") == "0"
    on = engine.save_basic({"bgm": "1"})
    assert on["ok"] is True
    assert engine.bgm_enabled() is True
    assert engine.get_setting("bgm") == "1"


def test_save_basic_accepts_the_same_words_as_other_switches(tmp_path, monkeypatch):
    engine = _open(tmp_path, monkeypatch)
    for raw in ("on", "true", "yes", "1"):
        assert engine.save_basic({"bgm": raw})["ok"] is True
        assert engine.bgm_enabled() is True
    for raw in ("off", "false", "no", "0", ""):
        assert engine.save_basic({"bgm": raw})["ok"] is True
        assert engine.bgm_enabled() is False


def test_save_basic_rejects_garbage_and_keeps_the_stored_value(tmp_path, monkeypatch):
    engine = _open(tmp_path, monkeypatch)
    engine.save_basic({"bgm": "0"})
    bad = engine.save_basic({"bgm": "maybe"})
    assert bad["ok"] is False
    assert engine.bgm_enabled() is False
    assert engine.get_setting("bgm") == "0"


def test_other_basic_fields_do_not_clear_bgm(tmp_path, monkeypatch):
    engine = _open(tmp_path, monkeypatch)
    engine.save_basic({"sketch_char_limit": "3500", "owner_appellation": "甲", "bgm": "0"})
    again = engine.save_basic({"sketch_char_limit": "4000"})
    assert again["ok"] is True
    assert engine.bgm_enabled() is False
    assert engine.sketch_char_limit() == 4000
    assert engine.get_setting("owner_appellation") == "甲"


def test_last_write_wins(tmp_path, monkeypatch):
    engine = _open(tmp_path, monkeypatch)
    engine.save_basic({"bgm": "0"})
    engine.save_basic({"bgm": "1"})
    engine.save_basic({"bgm": "0"})
    assert engine.bgm_enabled() is False
    assert engine.get_setting("bgm") == "0"


def test_pages_that_play_bgm_render_the_server_value(tmp_path, monkeypatch):
    engine = _open(tmp_path, monkeypatch)
    from rogmem import ui

    engine.save_basic({"bgm": "0"})
    for html in (ui.page("结晶记忆", "crystals", "<p>hello</p>"), ui.graph_page()):
        assert 'id="rga-toggle" aria-pressed="false" data-bgm="0"' in html
        assert 'data-state="paused"' in html
        assert 'aria-label="播放背景音乐"' in html
        script = _audio_script(html)
        assert 'toggle.getAttribute("data-bgm")' in script
        assert "/admin/api/settings/basic" in script
        assert "rogmem-graph-bgm-v1" not in script
        assert "localStorage" not in script
        assert "rogmem-bgm-position-v1" in script
    engine.save_basic({"bgm": "1"})
    opened = ui.page("记忆星图", "graph", "<p>star</p>")
    assert 'id="rga-toggle" aria-pressed="true" data-bgm="1"' in opened
    assert 'aria-label="暂停背景音乐"' in opened


def test_two_clients_follow_the_last_write(tmp_path, monkeypatch):
    _engine, first = _client(tmp_path, monkeypatch)
    second = TestClient(first.app)
    shut = first.post("/admin/api/settings/basic", json={"bgm": "0"})
    assert shut.status_code == 200
    assert shut.json()["config"]["bgm"] == "0"
    crystals = second.get("/admin/crystals")
    assert crystals.status_code == 200
    assert 'data-bgm="0"' in crystals.text
    opened = second.post("/admin/api/settings/basic", json={"bgm": "on"})
    assert opened.status_code == 200
    graph = first.get("/admin/graph")
    assert graph.status_code == 200
    assert 'data-bgm="1"' in graph.text
    assert "rogmem-graph-bgm-v1" not in _audio_script(graph.text)
