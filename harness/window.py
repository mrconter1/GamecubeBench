"""Put the Dolphin window on a chosen screen: a laptop's built-in display
(without stealing focus) or the primary monitor.

The laptop panel is the monitor whose connection is "internal"
(WmiMonitorConnectionParams.VideoOutputTechnology = 0x80000000), matched to
its \\\\.\\DISPLAYn name through EnumDisplayDevices. Windows only.
"""

import ctypes
import subprocess
import threading
import time
from ctypes import wintypes

user32 = ctypes.windll.user32
INTERNAL = 0x80000000

# Work in physical pixels: a laptop panel often runs at 150 % scaling, and a
# DPI-unaware process gets scaled-down coordinates that put Dolphin's
# (DPI-aware) window at the wrong size.
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except (AttributeError, OSError):
    pass


class _DD(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("DeviceName", wintypes.WCHAR * 32),
                ("DeviceString", wintypes.WCHAR * 128), ("StateFlags", wintypes.DWORD),
                ("DeviceID", wintypes.WCHAR * 128), ("DeviceKey", wintypes.WCHAR * 128)]


class _MI(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD),
                ("szDevice", wintypes.WCHAR * 32)]


def _internal_pnp_ids():
    out = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "Get-CimInstance -Namespace root\\wmi WmiMonitorConnectionParams | "
         "ForEach-Object { \"$($_.InstanceName)|$($_.VideoOutputTechnology)\" }"],
        capture_output=True, text=True, timeout=20).stdout
    ids = []
    for line in out.splitlines():
        if "|" in line:
            name, tech = line.rsplit("|", 1)
            if tech.strip().isdigit() and int(tech) == INTERNAL:
                parts = name.split("\\")
                if len(parts) > 1:
                    ids.append(parts[1])  # e.g. LEN403D
    return ids


def _display_name_for(pnp_ids):
    i = 0
    while True:
        a = _DD()
        a.cb = ctypes.sizeof(a)
        if not user32.EnumDisplayDevicesW(None, i, ctypes.byref(a), 0):
            return None
        m = _DD()
        m.cb = ctypes.sizeof(m)
        if a.StateFlags & 1 and user32.EnumDisplayDevicesW(a.DeviceName, 0, ctypes.byref(m), 0):
            if any(f"\\{pid}\\" in m.DeviceID for pid in pnp_ids):
                return a.DeviceName
        i += 1


def work_area(screen="laptop"):
    """(x, y, w, h) of a screen's work area in physical pixels, or None.
    "laptop" = the internal panel, "middle" = the primary monitor."""
    name = _display_name_for(_internal_pnp_ids()) if screen == "laptop" else None
    if screen == "laptop" and not name:
        return None
    found = []
    MONITORENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
                                         ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

    def cb(hmon, _hdc, _rect, _lp):
        mi = _MI()
        mi.cbSize = ctypes.sizeof(mi)
        user32.GetMonitorInfoW(hmon, ctypes.byref(mi))
        if (screen == "laptop" and mi.szDevice == name) or (screen == "middle" and mi.dwFlags & 1):
            r = mi.rcWork
            found.append((r.left, r.top, r.right - r.left, r.bottom - r.top))
        return True

    user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(cb), 0)
    return found[0] if found else None


def laptop_work_area():
    return work_area("laptop")


def _windows_of(pid):
    hwnds = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _lp):
        p = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value == pid and user32.IsWindowVisible(hwnd):
            hwnds.append(hwnd)
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return hwnds


def place(pid, previous_foreground, area, maximize=False, front=False, settle_s=12, timeout_s=60):
    """Move the process's windows onto a screen without activating them.
    For the first settle_s seconds after a window appears, keep correcting it
    (Dolphin resizes itself and grabs focus while it boots); after that, leave
    it alone so a click into the window works normally."""
    x, y, w, h = area
    SWP_NOACTIVATE, SWP_NOZORDER, SW_MAXIMIZE = 0x0010, 0x0004, 3
    first_seen = None
    end = time.time() + timeout_s
    while time.time() < end:
        hwnds = _windows_of(pid)
        if hwnds and first_seen is None:
            first_seen = time.time()
        if first_seen is not None and time.time() - first_seen > settle_s:
            return
        for hwnd in hwnds:
            if maximize and user32.IsZoomed(hwnd):
                continue
            r = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            if (r.left, r.top, r.right - r.left, r.bottom - r.top) != (x, y, w, h):
                user32.SetWindowPos(hwnd, None, x, y, w, h, SWP_NOACTIVATE | SWP_NOZORDER)
            if maximize:
                user32.ShowWindow(hwnd, SW_MAXIMIZE)  # maximizes on the screen it is on
        fg = user32.GetForegroundWindow()
        if hwnds and front and fg not in hwnds:
            _give_focus_back(hwnds[0])  # play mode: the game comes to the front
        elif hwnds and not front and previous_foreground and fg in hwnds:
            _give_focus_back(previous_foreground)
        time.sleep(0.1)


def _give_focus_back(hwnd):  # also used to bring a window to the front
    """SetForegroundWindow is refused for background processes unless the
    input queues are attached to the current foreground thread first."""
    fg = user32.GetForegroundWindow()
    fg_thread = user32.GetWindowThreadProcessId(fg, None)
    me = ctypes.windll.kernel32.GetCurrentThreadId()
    user32.AttachThreadInput(me, fg_thread, True)
    try:
        user32.SetForegroundWindow(hwnd)
    finally:
        user32.AttachThreadInput(me, fg_thread, False)


def start_placing(pid, screen="laptop", maximize=False, front=False):
    """Remember the current foreground window and place Dolphin in the background."""
    area = work_area(screen)
    if not area:
        print(f"{screen} screen not found; leaving the Dolphin window where it opens")
        return None
    prev = user32.GetForegroundWindow()
    t = threading.Thread(target=place, args=(pid, prev, area, maximize, front), daemon=True)
    t.start()
    return t
