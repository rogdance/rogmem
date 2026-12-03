"""Plan A companion: toggle the hidden 极空间 ROGMEM remote-access window.

The guardian hides each *new* tunnel window once (SW_HIDE keeps the window and
the tunnel alive) and then leaves it alone. This desktop shortcut is the user's
control: hidden -> show, visible -> hide again. It also writes an explicit
whitelist so a guardian restart cannot re-hide the window.

Closing this window still kills the tunnel — minimize or hide it instead.
"""
from __future__ import annotations

import ctypes
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import door_guardian as guardian  # noqa: E402  (module-level definitions only)

KEEP_VISIBLE = HERE / "keep_visible_windows.json"


def notify(text: str) -> None:
    """pythonw has no console; a small message box is the only feedback."""
    try:
        ctypes.windll.user32.MessageBoxW(0, text, "ROGMEM 窗口", 0x40)
    except Exception:
        pass


def main() -> int:
    windows = guardian.channel_windows()
    if not windows:
        notify(
            "没找到 ROGMEM 远程访问窗口。\n"
            "请先在极空间里点一次「远程访问 → ROGMEM」，新窗口会出现并自动隐藏。"
        )
        return 1

    u32 = guardian._win()[0]
    visible = [h for h in windows if u32.IsWindowVisible(h)]
    if visible:
        # Already visible (including minimized): put it back into the hidden
        # state. SW_HIDE is NOT close — the tunnel stays up.
        for hwnd in visible:
            u32.ShowWindow(hwnd, 0)
        notify(
            "ROGMEM 窗口已重新隐藏，没有关闭，记忆隧道仍然通。\n\n"
            "再双击一次本快捷方式可把它显示回来；不要点 × 关闭窗口。"
        )
        return 0

    keep = guardian.read_keep_visible()
    for hwnd in windows:
        u32.ShowWindow(hwnd, 9)  # SW_RESTORE
        u32.ShowWindow(hwnd, 5)  # SW_SHOW
        keep.add(hwnd)
    guardian.write_json_atomic(KEEP_VISIBLE, sorted(keep))
    notify(
        "已找回 ROGMEM 窗口。守护只会自动隐藏新窗口一次，之后不会再藏它。\n\n"
        "再双击一次本快捷方式可重新隐藏；不要点 × 关闭：关闭会拆掉记忆中枢的隧道。"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
