"""Collect operator-supervised Windows UI evidence from an existing test window."""
import argparse
import ctypes
from ctypes import wintypes
import json
from pathlib import Path
import sys
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pid", type=int, required=True, help="Electron Main process ID")
    parser.add_argument("--out", type=Path, required=True, help="New private evidence directory")
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("NOT VERIFIED: Windows required")
    from PIL import ImageGrab

    ui = ctypes.WinDLL("user32", use_last_error=True)
    ui.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    if not ui.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4)):
        raise ctypes.WinError(ctypes.get_last_error())
    ui.GetForegroundWindow.restype = wintypes.HWND
    args.out.mkdir(exist_ok=False)
    stages = {
        "default": "Fresh default size, device inventory",
        "minimum": "Drag lower corner inward to minimum",
        "maximized": "Maximize and scroll the table",
        "menu": "Open the native site menu without switching",
        "tabs": "Switch tabs, close one and return to Ground",
        "about": "Open About and check the build identity",
    }
    for stage, action in stages.items():
        input(f"{action}. Press Enter then focus the isolated test window within 7s.")
        time.sleep(7)
        hwnd = wintypes.HWND(ui.GetForegroundWindow())
        pid = wintypes.DWORD()
        ui.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value != args.pid or ui.IsIconic(hwnd):
            raise RuntimeError("Wrong foreground process or minimized")
        rect = wintypes.RECT()
        if not ui.GetWindowRect(hwnd, ctypes.byref(rect)):
            raise ctypes.WinError(ctypes.get_last_error())
        dpi = ui.GetDpiForWindow(hwnd)
        if not dpi:
            raise RuntimeError("DPI unknown")
        bounds = (rect.left, rect.top, rect.right, rect.bottom)
        shot = ImageGrab.grab(bbox=bounds, all_screens=True)
        if ui.GetForegroundWindow() != hwnd.value:
            raise RuntimeError("Focus changed during capture")
        shot.save(args.out / f"{stage}.png")
        data = dict(stage=stage, dpi=dpi, bounds_px=bounds, maximized=bool(ui.IsZoomed(hwnd)),
                    screen_px=[ui.GetSystemMetrics(i) for i in (0, 1)],
                    window_dip=[round(v * 96 / dpi, 1) for v in shot.size],
                    review="PENDING")
        (args.out / f"{stage}.json").write_text(json.dumps(data, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
