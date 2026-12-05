"""Product version is one pack stamp, not a live clock."""

from datetime import datetime, timezone

from rogmem.ui import about_page
from rogmem.version import (
    line_suffix,
    product_version,
    production_suffix,
    release_repo,
    shanghai_stamp,
)


def test_production_suffix_follows_the_repository():
    """Private rogmem-dev stamps DEV. Public rogmem stamps PUB."""
    assert production_suffix("https://github.com/roglabcn/rogmem-dev.git") == "DEV"
    assert production_suffix("git@github.com:roglabcn/rogmem-dev.git") == "DEV"
    assert production_suffix("roglabcn/rogmem-dev") == "DEV"
    assert production_suffix("https://github.com/roglabcn/rogmem.git") == "PUB"
    assert production_suffix("roglabcn/rogmem") == "PUB"
    try:
        production_suffix("roglabcn/other")
    except ValueError as error:
        assert "other" in str(error)
    else:
        raise AssertionError("unknown repository was given a suffix")


def test_release_repo_follows_the_suffix_and_is_not_swapped():
    """DEV is registered on the private repo. PUB is the public mirror."""
    assert release_repo("DEV") == "roglabcn/rogmem-dev"
    assert release_repo("dev") == "roglabcn/rogmem-dev"
    assert release_repo("PUB") == "roglabcn/rogmem"
    assert release_repo("DEV") != release_repo("PUB")
    try:
        release_repo("PRE")
    except ValueError as error:
        assert "PRE" in str(error)
    else:
        raise AssertionError("pre-release was given a release repository")


def test_line_suffix_is_the_process_channel_and_pre_is_not_a_line(monkeypatch):
    monkeypatch.setenv("ROGMEM_RELEASE", "DEV")
    assert line_suffix() == "DEV"
    monkeypatch.setenv("ROGMEM_RELEASE", "pub")
    assert line_suffix() == "PUB"
    monkeypatch.setenv("ROGMEM_RELEASE", "PRE")
    assert line_suffix() == ""
    monkeypatch.delenv("ROGMEM_RELEASE", raising=False)
    assert line_suffix() == ""


def test_stamp_uses_shanghai_clock():
    moment = datetime(2026, 10, 27, 10, 57, tzinfo=timezone.utc)
    assert shanghai_stamp(moment) == "2610271857"


def test_unpacked_run_does_not_invent_a_clock(monkeypatch):
    monkeypatch.delenv("ROGMEM_BUILD_STAMP", raising=False)
    monkeypatch.setattr("rogmem.version.pack_stamp", lambda: "")
    assert product_version() == "S-V1-未打包"


def test_pack_stamp_is_the_version(monkeypatch):
    monkeypatch.setenv("ROGMEM_BUILD_STAMP", "2610271857")
    monkeypatch.delenv("ROGMEM_RELEASE", raising=False)
    assert product_version() == "S-V1-2610271857"


def test_release_channel_marks_production_and_pre(monkeypatch):
    monkeypatch.setenv("ROGMEM_BUILD_STAMP", "2611072056")
    monkeypatch.setenv("ROGMEM_RELEASE", "dev")
    assert product_version() == "S-V1-2611072056-DEV"
    monkeypatch.setenv("ROGMEM_RELEASE", "pub")
    assert product_version() == "S-V1-2611072056-PUB"
    monkeypatch.setenv("ROGMEM_RELEASE", "PRE")
    assert product_version() == "S-V1-2611072056-PRE"
    monkeypatch.setenv("ROGMEM_RELEASE", "beta")
    assert product_version() == "S-V1-2611072056"


def test_bad_stamp_is_ignored(monkeypatch):
    monkeypatch.setenv("ROGMEM_BUILD_STAMP", "yesterday")
    monkeypatch.setattr("rogmem.version.Path.is_file", lambda _self: False)
    assert product_version() == "S-V1-未打包"


def test_about_page_names_both_versions_and_how_to_read_them():
    html = about_page("S-V1-2610271857-DEV", plugin="P-V1-2610271200-DEV")
    assert "关于我们" in html and "关于ROGMEM" not in html
    assert "S-V1-2610271857-DEV" in html and "P-V1-2610271200-DEV" in html
    assert "服务器版本" in html and "插件版本" in html
    assert "版本号怎么读" in html and "S-V1-打包时间-后缀" in html and "P-V1-打包时间-后缀" in html
    assert "/admin/settings/about" in html and "/admin/hosts" in html
    assert "C-V1" not in html
    assert "致谢" in html
    assert "Tencent · <a href='https://github.com/Tencent/WeKnora'" in html
    assert "Techartist · <a href='https://codepen.io/VoXelo/pen/dPMeGze'" in html
    assert "<span>署名</span>ROGLAB 顽皮实验室" in html
    assert "<span>官网</span><a href='https://www.roglab.cn' target='_blank' rel='noopener'>www.roglab.cn</a>" in html
    links = html.split("<ul class='about-links'>", 1)[1].split("</ul>", 1)[0]
    assert links.index("署名") < links.index("www.roglab.cn") < links.index("github.com/roglabcn/rogmem")
    assert "Rogdance" not in html
    assert "href='https://github.com/roglabcn/rogmem'" in html
    assert ">https://github.com/roglabcn/rogmem</a>" in html
    assert "github.com/rogdance" not in html
    assert "cosmos" not in html.lower()


def test_both_labels_share_one_grammar(monkeypatch):
    from rogmem.version import plugin_label, version_label

    monkeypatch.setenv("ROGMEM_RELEASE", "DEV")
    assert plugin_label("2611221408") == "P-V1-2611221408-DEV"
    assert version_label("S", "2611221408", "DEV") == "S-V1-2611221408-DEV"
    assert plugin_label("") == "P-V1-未打包"


def test_nav_puts_the_version_left_of_model_health(monkeypatch):
    """版本号靠右，模型状态圆点贴在版本号右侧，音乐按钮在其右、折叠导航按钮之前。"""
    monkeypatch.setenv("ROGMEM_BUILD_STAMP", "2610271857")
    html = about_page("S-V1-2610271857")
    header = html.split("<main", 1)[0]
    assert '<span class="ver">S-V1-2610271857</span>' in header
    assert header.index("</nav>") < header.index('class="ver"') < header.index('id="model-health"')
    assert header.index('id="model-health"') < header.index('id="rga-toggle"') < header.index('id="nav-toggle"')
    assert 'savedTheme !== "light"' in header
    assert 'setAttribute("data-theme", "dark")' in header
    assert 'id="theme"' not in header
    assert "theme-moon" not in header and "theme-sun" not in header
    style = " ".join(html.split("</style>", 1)[0].split())
    assert "header .ver { margin-left: auto;" in style
    assert "header .model-health {" in style
