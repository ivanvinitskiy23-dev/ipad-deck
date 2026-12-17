#!/usr/bin/env python3
"""iPad Deck hub — local Stream Deck–style panel for Windows (and later Linux)."""

from __future__ import annotations

import base64
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from http.server import BaseHTTPRequestHandler, SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlparse
from urllib.request import Request, build_opener, HTTPCookieProcessor, urlopen
from http.cookiejar import CookieJar

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
# 8787 avoids a stuck zombie listener that sometimes owns 8080 without admin rights.
PORT = int(os.environ.get("IPAD_DECK_PORT", "8787"))
HOST = os.environ.get("IPAD_DECK_HOST", "0.0.0.0")
STARTED_AT = time.time()


def lan_ips() -> list[str]:
    ips: list[str] = []
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    if not ips:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            ips.append(s.getsockname()[0])
            s.close()
        except OSError:
            pass
    return ips


def disk_free_gb(path: str = "C:\\") -> float | None:
    try:
        usage = shutil.disk_usage(path if platform.system() == "Windows" else "/")
        return round(usage.free / (1024**3), 1)
    except OSError:
        return None


_net_last: tuple[float, tuple[int, int]] | None = None


def net_rates() -> dict:
    """LAN up/down rates from psutil counters (cheap, non-blocking)."""
    global _net_last
    try:
        import psutil

        now = time.time()
        io = psutil.net_io_counters()
        cur = (io.bytes_sent, io.bytes_recv)
        if _net_last is None:
            _net_last = (now, cur)
            return {"up_kbps": 0.0, "down_kbps": 0.0}
        t0, prev = _net_last
        dt = now - t0
        if dt <= 0:
            return {"up_kbps": 0.0, "down_kbps": 0.0}
        up = max(0.0, (cur[0] - prev[0]) / dt / 1024.0)
        down = max(0.0, (cur[1] - prev[1]) / dt / 1024.0)
        _net_last = (now, cur)
        return {"up_kbps": round(up, 1), "down_kbps": round(down, 1)}
    except Exception:
        return {"up_kbps": 0.0, "down_kbps": 0.0}


def disks_payload() -> list[dict]:
    out: list[dict] = []
    for letter in ("C:", "D:"):
        free = disk_free_gb(letter + "\\")
        if free is not None:
            out.append({"drive": letter, "free_gb": free})
    return out


def key_tap(vk: int) -> None:
    if platform.system() != "Windows":
        return
    import ctypes

    user32 = ctypes.windll.user32
    KEYEVENTF_KEYUP = 0x0002
    user32.keybd_event(vk, 0, 0, 0)
    user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)


# Remember last set level for the tablet UI.
_last_volume = 50
_muted = False
_com_local = threading.local()


def _com_init() -> None:
    """pycaw/comtypes need COM initialised once per thread (HTTP threads are fresh)."""
    if platform.system() != "Windows" or getattr(_com_local, "ok", False):
        return
    try:
        import comtypes  # type: ignore

        comtypes.CoInitialize()
    except Exception:
        pass
    _com_local.ok = True


def _endpoint_volume():
    from pycaw.pycaw import AudioUtilities

    _com_init()
    return AudioUtilities.GetSpeakers().EndpointVolume


def _set_volume_windows(percent: int) -> bool:
    """Absolute master volume via pycaw."""
    try:
        ev = _endpoint_volume()
        ev.SetMute(0, None)
        ev.SetMasterVolumeLevelScalar(max(0.0, min(1.0, percent / 100.0)), None)
        return True
    except Exception:
        return False


def _get_volume_windows() -> int | None:
    try:
        return int(round(_endpoint_volume().GetMasterVolumeLevelScalar() * 100))
    except Exception:
        return None


def _get_mute_windows() -> bool | None:
    try:
        return bool(_endpoint_volume().GetMute())
    except Exception:
        return None


def action_vol_set(percent: int | float | str) -> str:
    global _last_volume, _muted
    try:
        p = int(round(float(percent)))
    except (TypeError, ValueError):
        return "bad volume"
    p = max(0, min(100, p))

    if platform.system() == "Windows":
        ok = _set_volume_windows(p)
        if not ok:
            for _ in range(50):
                key_tap(0xAE)
            steps = int(round(p / 2.0))
            for _ in range(steps):
                key_tap(0xAF)
        real = _get_volume_windows()
        _last_volume = real if real is not None else p
        _muted = _last_volume == 0
        return f"volume {_last_volume}%"

    for cmd in (
        ["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{p}%"],
        ["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{p}%"],
    ):
        try:
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            _last_volume = p
            _muted = p == 0
            return f"volume {p}%"
        except OSError:
            continue
    return "volume control unavailable"


def action_mute() -> str:
    global _muted
    if platform.system() == "Windows":
        try:
            ev = _endpoint_volume()
            want = not bool(ev.GetMute())
            ev.SetMute(1 if want else 0, None)
            _muted = want
        except Exception:
            key_tap(0xAD)
            _muted = not _muted
        return "muted" if _muted else f"unmuted ({_last_volume}%)"
    key_tap(0xAD)
    return "mute toggled"


def action_vol_up() -> str:
    global _last_volume
    return action_vol_set(min(100, _last_volume + 5))


def action_vol_down() -> str:
    global _last_volume
    return action_vol_set(max(0, _last_volume - 5))


def action_lock() -> str:
    if platform.system() == "Windows":
        import ctypes

        ctypes.windll.user32.LockWorkStation()
        return "locked"
    subprocess.Popen(["loginctl", "lock-session"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return "lock requested"


def _first_existing(candidates: list[Path]) -> Path | None:
    for p in candidates:
        if p and p.exists():
            return p
    return None


def find_cursor() -> Path | None:
    local = os.environ.get("LOCALAPPDATA", "")
    candidates = [
        Path(local) / "Programs" / "cursor" / "Cursor.exe" if local else None,
        Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Cursor" / "Cursor.exe",
        Path(shutil.which("cursor") or ""),
    ]
    return _first_existing([p for p in candidates if p])


def find_chrome() -> Path | None:
    local = os.environ.get("LOCALAPPDATA", "")
    pf = os.environ.get("PROGRAMFILES", r"C:\Program Files")
    pf86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
    return _first_existing(
        [
            Path(pf) / "Google" / "Chrome" / "Application" / "chrome.exe",
            Path(pf86) / "Google" / "Chrome" / "Application" / "chrome.exe",
            Path(local) / "Google" / "Chrome" / "Application" / "chrome.exe" if local else None,
            Path(shutil.which("chrome") or ""),
        ]
    )


def find_telegram() -> Path | None:
    local = os.environ.get("LOCALAPPDATA", "")
    roaming = os.environ.get("APPDATA", "")
    return _first_existing(
        [
            Path(roaming) / "Telegram Desktop" / "Telegram.exe" if roaming else None,
            Path(local) / "Telegram Desktop" / "Telegram.exe" if local else None,
        ]
    )


def find_discord() -> Path | None:
    local = os.environ.get("LOCALAPPDATA", "")
    if not local:
        return None
    direct = Path(local) / "Discord" / "Discord.exe"
    if direct.exists():
        return direct
    root = Path(local) / "Discord"
    if root.exists():
        apps = sorted(root.glob("app-*/Discord.exe"), reverse=True)
        if apps:
            return apps[0]
    return None


def find_steam() -> Path | None:
    pf = os.environ.get("PROGRAMFILES", r"C:\Program Files")
    pf86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
    return _first_existing(
        [
            Path(pf86) / "Steam" / "steam.exe",
            Path(pf) / "Steam" / "steam.exe",
            Path(shutil.which("steam") or ""),
        ]
    )


def find_faceit() -> Path | None:
    local = os.environ.get("LOCALAPPDATA", "")
    pf = os.environ.get("PROGRAMFILES", r"C:\Program Files")
    pf86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
    return _first_existing(
        [
            Path(local) / "FaceIt" / "FACEIT.exe" if local else None,
            Path(local) / "FACEIT" / "FACEIT.exe" if local else None,
            Path(local) / "Programs" / "FACEIT" / "FACEIT.exe" if local else None,
            Path(local) / "Programs" / "faceit" / "FACEIT.exe" if local else None,
            Path(pf) / "FACEIT" / "FACEIT.exe",
            Path(pf86) / "FACEIT" / "FACEIT.exe",
        ]
    )


def find_faceit_ac() -> Path | None:
    pf = os.environ.get("PROGRAMFILES", r"C:\Program Files")
    pf86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
    local = os.environ.get("LOCALAPPDATA", "")
    return _first_existing(
        [
            Path(pf) / "FACEIT AC" / "faceitclient.exe",
            Path(pf86) / "FACEIT AC" / "faceitclient.exe",
            Path(pf) / "FACEIT Anti-Cheat" / "faceitclient.exe",
            Path(pf86) / "FACEIT Anti-Cheat" / "faceitclient.exe",
            Path(local) / "Programs" / "FACEIT Anti-Cheat" / "faceitclient.exe" if local else None,
            Path(local) / "Programs" / "FACEIT AC" / "faceitclient.exe" if local else None,
        ]
    )


def action_open_exe(exe: Path | None, label: str) -> str:
    if not exe:
        return f"{label} not found"
    subprocess.Popen(
        [str(exe)],
        cwd=str(exe.parent),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return f"started {label}"


def action_steam_applaunch(app_id: int, label: str) -> str:
    steam = find_steam()
    if steam:
        subprocess.Popen(
            [str(steam), "-applaunch", str(app_id)],
            cwd=str(steam.parent),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return f"started {label}"
    try:
        os.startfile(f"steam://rungameid/{app_id}")  # type: ignore[attr-defined]
        return f"started {label}"
    except Exception:
        return f"{label} not found (Steam)"


def action_open_cursor() -> str:
    return action_open_exe(find_cursor(), "Cursor")


def action_open_chrome() -> str:
    return action_open_exe(find_chrome(), "Chrome")


def action_open_telegram() -> str:
    return action_open_exe(find_telegram(), "Telegram")


def action_open_discord() -> str:
    return action_open_exe(find_discord(), "Discord")


def action_open_steam() -> str:
    return action_open_exe(find_steam(), "Steam")


def action_open_faceit() -> str:
    return action_open_exe(find_faceit(), "FACEIT")


def action_open_faceit_ac() -> str:
    return action_open_exe(find_faceit_ac(), "FACEIT AC")


def action_open_faceit_stack() -> str:
    """One tap: FACEIT Anti-Cheat + FACEIT client."""
    parts = []
    ac = find_faceit_ac()
    client = find_faceit()
    if ac:
        action_open_exe(ac, "FACEIT AC")
        parts.append("AC")
        time.sleep(0.6)
    if client:
        action_open_exe(client, "FACEIT")
        parts.append("FACEIT")
    if not parts:
        return "FACEIT / AC not found"
    return "started " + " + ".join(parts)


def action_open_cs2() -> str:
    return action_steam_applaunch(730, "CS2")


def action_open_pubg() -> str:
    return action_steam_applaunch(578080, "PUBG")


# ---- audio output scenes (headphones / bluetooth) ----

def _is_motherboard_audio(name: str) -> bool:
    n = (name or "").lower()
    return (
        "high definition audio device" in n
        or "realtek" in n
    )


def _is_bluetooth_name(name: str) -> bool:
    """BT speakers often show as Headphones/Headset (Brand) with no 'Bluetooth' word."""
    n = (name or "").lower()
    keys = (
        "bluetooth", "a2dp", "hands-free", "headset (wireless)",
        "bt stereo", "airpods", "galaxy buds",
    )
    if any(k in n for k in keys):
        return True
    # e.g. Headphones (3- REAL-EL X-711) — Windows BT stereo render
    if (n.startswith("headphones") or n.startswith("headset")) and not _is_motherboard_audio(n):
        if not _is_monitor_name(n) and not _is_junk_render(n):
            return True
    return False


def _is_monitor_name(name: str) -> bool:
    n = (name or "").lower()
    keys = ("nvidia", "hdmi", "display audio", "monitor", "amd hdmi", "intel(r) display")
    return any(k in n for k in keys)


def _is_junk_render(name: str) -> bool:
    """Skip odd endpoints like 'Speakers (fifine Microphone)'."""
    n = (name or "").lower()
    if "fifine" in n and "microphone" in n:
        return True
    if "stereo mix" in n or "what u hear" in n:
        return True
    return False


def _is_wired_home_name(name: str) -> bool:
    """Wired headphones = Speakers/Headphones (High Definition Audio Device)."""
    n = (name or "").lower()
    if _is_bluetooth_name(n) or _is_monitor_name(n) or _is_junk_render(n):
        return False
    if not _is_motherboard_audio(n):
        return False
    return n.startswith("speakers") or n.startswith("headphones")


def _device_kind(name: str) -> str:
    """Map Windows endpoint → UI scene: headphones | bluetooth | other."""
    if _is_junk_render(name) or _is_monitor_name(name):
        return "other"
    if _is_bluetooth_name(name):
        return "bluetooth"
    if _is_wired_home_name(name):
        return "headphones"
    return "other"


def _set_default_endpoint(device_id: str) -> bool:
    if platform.system() != "Windows":
        return False
    try:
        from ctypes import c_void_p
        from ctypes.wintypes import BOOL, DWORD, LPCWSTR

        from comtypes import CLSCTX_ALL, COMMETHOD, GUID, HRESULT, IUnknown, POINTER, CoCreateInstance

        class IPolicyConfig(IUnknown):
            _iid_ = GUID("{f8679f50-850a-41cf-9c72-430f290290c8}")
            _methods_ = (
                COMMETHOD([], HRESULT, "GetMixFormat", (["in"], LPCWSTR, "deviceId"), (["out"], POINTER(c_void_p), "format")),
                COMMETHOD([], HRESULT, "GetDeviceFormat", (["in"], LPCWSTR, "deviceId"), (["in"], BOOL, "default"), (["out"], POINTER(c_void_p), "format")),
                COMMETHOD([], HRESULT, "ResetDeviceFormat", (["in"], LPCWSTR, "deviceId")),
                COMMETHOD([], HRESULT, "SetDeviceFormat", (["in"], LPCWSTR, "deviceId"), (["in"], c_void_p, "format"), (["in"], c_void_p, "format2")),
                COMMETHOD([], HRESULT, "GetProcessingPeriod", (["in"], LPCWSTR, "deviceId"), (["in"], BOOL, "default"), (["out"], POINTER(c_void_p), "period"), (["out"], POINTER(c_void_p), "period2")),
                COMMETHOD([], HRESULT, "SetProcessingPeriod", (["in"], LPCWSTR, "deviceId"), (["in"], c_void_p, "period")),
                COMMETHOD([], HRESULT, "GetShareMode", (["in"], LPCWSTR, "deviceId"), (["out"], POINTER(c_void_p), "mode")),
                COMMETHOD([], HRESULT, "SetShareMode", (["in"], LPCWSTR, "deviceId"), (["in"], c_void_p, "mode")),
                COMMETHOD([], HRESULT, "GetPropertyValue", (["in"], LPCWSTR, "deviceId"), (["in"], c_void_p, "key"), (["out"], POINTER(c_void_p), "value")),
                COMMETHOD([], HRESULT, "SetPropertyValue", (["in"], LPCWSTR, "deviceId"), (["in"], c_void_p, "key"), (["in"], c_void_p, "value")),
                COMMETHOD([], HRESULT, "SetDefaultEndpoint", (["in"], LPCWSTR, "deviceId"), (["in"], DWORD, "role")),
                COMMETHOD([], HRESULT, "SetEndpointVisibility", (["in"], LPCWSTR, "deviceId"), (["in"], BOOL, "visible")),
            )

        clsid = GUID("{870af99c-171d-4f9e-af0d-e63df40c2bc9}")
        cfg = CoCreateInstance(clsid, IPolicyConfig, CLSCTX_ALL)
        for role in (0, 1, 2):  # console / multimedia / communications
            cfg.SetDefaultEndpoint(device_id, role)
        return True
    except Exception:
        return False


def _short_device_name(name: str) -> str:
    n = (name or "").strip()
    if "(" in n and ")" in n:
        inner = n.split("(", 1)[1].rsplit(")", 1)[0].strip()
        # Windows duplicate prefixes: "2- Brand", "3- Brand"
        inner = re.sub(r"^\d+\s*[-–—]\s*", "", inner).strip()
        low = inner.lower()
        if inner and "high definition audio" not in low and "nvidia" not in low:
            if low.endswith(" hands-free"):
                inner = inner[: -len(" hands-free")].strip()
            return inner[:28]
        n = n.split("(", 1)[0].strip() or n
    return n[:28]


def get_audio_payload() -> dict:
    empty = {
        "default_id": "",
        "default_name": "",
        "default_kind": "headphones",
        "scenes": {
            "headphones": {"id": "", "name": "Headphones", "available": False},
            "bluetooth": {"id": "", "name": "Bluetooth", "available": False},
        },
    }
    if platform.system() != "Windows":
        return empty
    try:
        from pycaw.pycaw import AudioUtilities

        _com_init()
        default = AudioUtilities.GetSpeakers()
        default_id = getattr(default, "id", "") or ""
        default_name = getattr(default, "FriendlyName", "") or ""
        default_kind = _device_kind(default_name)

        hp_active = None
        hp_pref = None
        bt_best = None

        for d in AudioUtilities.GetAllDevices():
            if not d or not getattr(d, "id", None):
                continue
            did = d.id
            if not str(did).startswith("{0.0.0"):
                continue
            name = getattr(d, "FriendlyName", "") or ""
            state = str(getattr(d, "state", "") or "")
            kind = _device_kind(name)
            if kind == "other":
                continue
            active = "Active" in state
            entry = {"id": did, "name": name, "state": state}

            if kind == "headphones":
                if hp_pref is None:
                    hp_pref = entry
                score = 0
                nl = name.lower()
                if nl.startswith("speakers"):
                    score += 4  # user's wired default
                if "high definition audio" in nl:
                    score += 3
                if "realtek" in nl:
                    score += 2
                if active:
                    score += 5
                if hp_active is None or score > hp_active.get("_score", -1):
                    e2 = dict(entry)
                    e2["_score"] = score
                    hp_active = e2
            elif kind == "bluetooth":
                # Prefer Active stereo Headphones over Hands-Free / NotPresent clones
                score = 0
                nl = name.lower()
                if active:
                    score += 20
                if nl.startswith("headphones"):
                    score += 8
                elif "hands-free" in nl:
                    score -= 5
                if default_id and did == default_id:
                    score += 15
                if bt_best is None or score > bt_best.get("_score", -1):
                    e2 = dict(entry)
                    e2["_score"] = score
                    bt_best = e2

        if default_id and default_kind == "headphones":
            hp_active = {"id": default_id, "name": default_name, "state": "Active", "_score": 99}
        if default_id and default_kind == "bluetooth":
            bt_best = {"id": default_id, "name": default_name, "state": "Active", "_score": 99}

        hp = hp_active or hp_pref
        bt = bt_best if (bt_best and "Active" in (bt_best.get("state") or "")) else None

        ui_kind = "headphones"
        if bt and default_id and default_id == bt.get("id"):
            ui_kind = "bluetooth"
        elif hp and default_id and default_id == hp.get("id"):
            ui_kind = "headphones"
        elif default_kind == "bluetooth" and bt:
            ui_kind = "bluetooth"

        return {
            "default_id": default_id,
            "default_name": _short_device_name(default_name) or default_name,
            "default_kind": ui_kind,
            "scenes": {
                "headphones": {
                    "id": (hp or {}).get("id", ""),
                    "name": _short_device_name((hp or {}).get("name", "")) or "Headphones",
                    "available": bool(hp and hp.get("id")),
                },
                "bluetooth": {
                    "id": (bt or {}).get("id", ""),
                    "name": _short_device_name((bt or {}).get("name", "")) or "Bluetooth",
                    "available": bool(bt),
                },
            },
        }
    except Exception:
        return empty


def action_audio_scene(scene: str) -> str:
    scene = (scene or "").strip().lower()
    if scene == "speakers":
        scene = "bluetooth"
    if scene not in ("headphones", "bluetooth"):
        return "bad scene"
    info = get_audio_payload()
    sc = info["scenes"].get(scene) or {}
    if not sc.get("available") or not sc.get("id"):
        if scene == "bluetooth":
            return "bluetooth offline"
        return f"{scene} unavailable"
    if not _set_default_endpoint(sc["id"]):
        return "switch failed"
    time.sleep(0.15)
    return f"{scene}: {sc.get('name') or scene}"


def _macro_flush_dns() -> str:
    out = subprocess.run(
        ["ipconfig", "/flushdns"],
        capture_output=True,
        text=True,
        check=False,
    )
    return "dns flushed" if out.returncode == 0 else "flush failed"


def _macro_empty_recycle() -> str:
    out = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            "Clear-RecycleBin -Force -ErrorAction SilentlyContinue",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    return "recycle bin emptied" if out.returncode == 0 else "clean failed"


def _macro_sleep_pc() -> str:
    if platform.system() != "Windows":
        return "windows only"
    subprocess.Popen(
        ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return "sleep requested"


MACROS: dict = {
    "flush_dns": _macro_flush_dns,
    "recycle_empty": _macro_empty_recycle,
    "sleep_pc": _macro_sleep_pc,
}


def action_macro(name: str) -> str:
    fn = MACROS.get((name or "").strip())
    if not fn:
        return f"unknown macro: {name}"
    return fn()


ACTIONS = {
    "mute": action_mute,
    "vol_up": action_vol_up,
    "vol_down": action_vol_down,
    "lock": action_lock,
    "cursor": action_open_cursor,
    "chrome": action_open_chrome,
    "telegram": action_open_telegram,
    "discord": action_open_discord,
    "steam": action_open_steam,
    "faceit": action_open_faceit,
    "faceit_ac": action_open_faceit_ac,
    "faceit_stack": action_open_faceit_stack,
    "cs2": action_open_cs2,
    "pubg": action_open_pubg,
    "media_play": lambda: action_media("play"),
    "media_pause": lambda: action_media("pause"),
    "media_toggle": lambda: action_media("toggle"),
    "media_prev": lambda: action_media("prev"),
    "media_next": lambda: action_media("next"),
}


def friendly_app(app: str) -> str:
    a = (app or "").lower()
    if not a:
        return ""
    if "chrome" in a or "google.chrome" in a:
        return "Chrome"
    if "spotify" in a:
        return "Spotify"
    if "telegram" in a:
        return "Telegram"
    if "discord" in a:
        return "Discord"
    if "msedge" in a or a.endswith("edge") or "microsoft.edge" in a:
        return "Edge"
    if "firefox" in a:
        return "Firefox"
    if "vlc" in a:
        return "VLC"
    if "itunes" in a or "applemusic" in a or "mediaplayer" in a:
        return "Music"
    if "yandex" in a:
        return "Yandex"
    if "firefox" in a:
        return "Firefox"
    # strip .exe leftovers
    if "\\" in app:
        app = app.split("\\")[-1]
    if app.lower().endswith(".exe"):
        app = app[:-4]
    return app[:18]


_EMPTY_NP = {
    "playing": False,
    "title": "",
    "artist": "",
    "app": "",
    "app_label": "",
    "status": "stopped",
    "has_art": False,
    "art_rev": 0,
}
_now_playing_cache: dict = dict(_EMPTY_NP)
_np_lock = threading.Lock()
_np_thread_started = False

_cover_lock = threading.Lock()
_cover_bytes: bytes | None = None
_cover_ctype = "image/jpeg"
_cover_key = ""
_cover_rev = 0


async def _thumb_from_props(props) -> tuple[bytes | None, str]:
    try:
        thumb = props.thumbnail
        if not thumb:
            return None, ""
        stream = await thumb.open_read_async()
        if not stream:
            return None, ""
        size = int(getattr(stream, "size", 0) or 0)
        if size <= 0 or size > 2_500_000:
            return None, ""
        ctype = str(getattr(stream, "content_type", "") or "image/jpeg")
        from winrt.windows.storage.streams import DataReader

        reader = DataReader(stream)
        await reader.load_async(size)
        buf = reader.read_buffer(size)
        data = bytes(buf)
        if data[:8].startswith(b"\x89PNG"):
            ctype = "image/png"
        elif data[:2] == b"\xff\xd8":
            ctype = "image/jpeg"
        return data, ctype
    except Exception:
        return None, ""


def _fetch_now_playing_async() -> dict:
    """Blocking read of Windows SMTC (call only from background thread)."""
    empty = dict(_EMPTY_NP)
    if platform.system() != "Windows":
        return empty
    try:
        import asyncio

        async def _read():
            from winrt.windows.media.control import (
                GlobalSystemMediaTransportControlsSessionManager as MediaManager,
                GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlayStatus,
            )

            mgr = await MediaManager.request_async()
            session = mgr.get_current_session()
            if not session:
                return empty, None, ""
            props = await session.try_get_media_properties_async()
            info = session.get_playback_info()
            status_name = "stopped"
            playing = False
            try:
                st = info.playback_status
                if st == PlayStatus.PLAYING:
                    status_name = "playing"
                    playing = True
                elif st == PlayStatus.PAUSED:
                    status_name = "paused"
                elif st == PlayStatus.STOPPED:
                    status_name = "stopped"
                else:
                    status_name = "other"
            except Exception:
                pass
            app = ""
            try:
                app = session.source_app_user_model_id or ""
                if "\\" in app:
                    app = app.split("\\")[-1]
                if app.lower().endswith(".exe"):
                    app = app[:-4]
            except Exception:
                pass
            title = (props.title or "").strip()
            artist = (props.artist or "").strip()
            if not title and not artist:
                return empty, None, ""
            art_bytes, art_ctype = await _thumb_from_props(props)
            payload = {
                "playing": playing,
                "title": title,
                "artist": artist,
                "app": app,
                "app_label": friendly_app(app),
                "status": status_name,
                "has_art": False,
                "art_rev": 0,
            }
            return payload, art_bytes, art_ctype

        payload, art_bytes, art_ctype = asyncio.run(_read())
        if not payload.get("title") and not payload.get("artist"):
            return empty

        key = f"{payload.get('title')}|{payload.get('artist')}|{payload.get('app')}"
        global _cover_bytes, _cover_ctype, _cover_key, _cover_rev
        with _cover_lock:
            if art_bytes:
                if key != _cover_key or art_bytes != _cover_bytes:
                    _cover_rev += 1
                _cover_bytes = art_bytes
                _cover_ctype = art_ctype or "image/jpeg"
                _cover_key = key
                payload["has_art"] = True
                payload["art_rev"] = _cover_rev
            else:
                if key != _cover_key:
                    _cover_bytes = None
                    _cover_key = key
                    _cover_rev += 1
                payload["has_art"] = bool(_cover_bytes) and _cover_key == key
                payload["art_rev"] = _cover_rev if payload["has_art"] else 0
        return payload
    except Exception:
        return empty


def _media_command_async(cmd: str) -> str:
    if platform.system() != "Windows":
        return "media unsupported"
    try:
        import asyncio

        async def _run():
            from winrt.windows.media.control import (
                GlobalSystemMediaTransportControlsSessionManager as MediaManager,
            )

            mgr = await MediaManager.request_async()
            session = mgr.get_current_session()
            if not session:
                return "no media session"
            if cmd == "play":
                await session.try_play_async()
                return "play"
            if cmd == "pause":
                await session.try_pause_async()
                return "pause"
            if cmd == "prev":
                await session.try_skip_previous_async()
                return "prev"
            if cmd == "next":
                await session.try_skip_next_async()
                return "next"
            if cmd == "toggle":
                info = session.get_playback_info()
                try:
                    from winrt.windows.media.control import (
                        GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlayStatus,
                    )

                    if info.playback_status == PlayStatus.PLAYING:
                        await session.try_pause_async()
                        return "pause"
                except Exception:
                    pass
                await session.try_play_async()
                return "play"
            return "unknown media cmd"

        return asyncio.run(_run())
    except Exception as exc:
        return f"media error: {exc}"


def action_media(cmd: str) -> str:
    result = _media_command_async(cmd)
    try:
        data = _fetch_now_playing_async()
        with _np_lock:
            _now_playing_cache.clear()
            _now_playing_cache.update(data)
    except Exception:
        pass
    return result


def get_now_playing() -> dict:
    with _np_lock:
        return dict(_now_playing_cache)


def get_cover() -> tuple[bytes | None, str]:
    with _cover_lock:
        return _cover_bytes, _cover_ctype


def _now_playing_worker() -> None:
    while True:
        try:
            data = _fetch_now_playing_async()
            with _np_lock:
                _now_playing_cache.clear()
                _now_playing_cache.update(data)
            _maybe_bump_state()
        except Exception:
            pass
        time.sleep(1.5)


def start_now_playing_worker() -> None:
    global _np_thread_started
    if _np_thread_started:
        return
    _np_thread_started = True
    th = threading.Thread(target=_now_playing_worker, name="now-playing", daemon=True)
    th.start()


# Living data (weather / alert / news) moved to static/gadget-core.js (client-side).


# Cached system bits — NEVER call pycaw/COM inside HTTP handlers (hangs old Safari).
_sys_lock = threading.Lock()
_audio_cache: dict = {
    "default_id": "",
    "default_name": "",
    "default_kind": "headphones",
    "scenes": {
        "headphones": {"id": "", "name": "Headphones", "available": False},
        "bluetooth": {"id": "", "name": "Bluetooth", "available": False},
    },
}
_sys_meta = {
    "hostname": socket.gethostname(),
    "os": f"{platform.system()} {platform.release()}",
    "python": platform.python_version(),
    "ips": [],
    "disk_free_gb": None,
}
_sys_thread_started = False

# Long-poll revision — clients wait on /api/events?rev=N until state changes.
_state_cond = threading.Condition()
_state_rev = 1
_last_state_sig = ""


def _bump_state_rev() -> int:
    global _state_rev
    with _state_cond:
        _state_rev += 1
        _state_cond.notify_all()
        return _state_rev


def _state_signature() -> str:
    np = get_now_playing()
    with _sys_lock:
        audio = _audio_cache or {}
        hw = _hw_cache or {}
        def_id = str(audio.get("default_id") or "")
        hw_line = str(hw.get("line") or "")
        net = _sys_meta.get("net") or {}
        net_sig = f"{int(net.get('up_kbps') or 0) // 50}:{int(net.get('down_kbps') or 0) // 50}"
    return "|".join(
        [
            str(_last_volume),
            "1" if _muted else "0",
            def_id,
            "1" if np.get("playing") else "0",
            str(np.get("title") or ""),
            str(np.get("artist") or ""),
            str(np.get("art_rev") or 0),
            hw_line,
            net_sig,
        ]
    )


def _maybe_bump_state() -> None:
    """Bump rev when cached status signature changes (wakes /api/events waiters)."""
    global _last_state_sig, _state_rev
    try:
        sig = _state_signature()
    except Exception:
        return
    with _state_cond:
        if sig == _last_state_sig:
            return
        _last_state_sig = sig
        _state_rev += 1
        _state_cond.notify_all()

# PC vitals for titlebar — prefer LibreHardwareMonitor HTTP (/data.json), else NVML/psutil.
HW_CPU_HOT_C = float(os.environ.get("IPAD_DECK_CPU_HOT", "85"))
HW_GPU_HOT_C = float(os.environ.get("IPAD_DECK_GPU_HOT", "80"))
HW_WARN_C = float(os.environ.get("IPAD_DECK_TEMP_WARN", "70"))
LHM_PORT = int(os.environ.get("IPAD_DECK_LHM_PORT", "8085"))
_hw_cache: dict = {
    "cpu_temp_c": None,
    "cpu_load": None,
    "gpu_temp_c": None,
    "gpu_load": None,
    "gpu_fan": None,
    "fan_rpm": None,
    "ram_percent": None,
    "ram_used_gb": None,
    "ram_total_gb": None,
    "cpu_spark": "",
    "gpu_spark": "",
    "line": "",
    "hot": False,
    "warn": False,
    "source": "",
}
_nvml_ok: bool | None = None
_SPARK_CHARS = "▁▂▃▄▅▆▇█"
_cpu_hist: deque[float] = deque(maxlen=6)
_gpu_hist: deque[float] = deque(maxlen=6)


def _sparkline(values: deque[float], lo: float = 30.0, hi: float = 90.0) -> str:
    if not values:
        return ""
    out: list[str] = []
    span = max(1.0, hi - lo)
    for v in values:
        norm = max(0.0, min(1.0, (float(v) - lo) / span))
        idx = int(round(norm * (len(_SPARK_CHARS) - 1)))
        out.append(_SPARK_CHARS[idx])
    return "".join(out)


def _hw_empty() -> dict:
    return {
        "cpu_temp_c": None,
        "cpu_load": None,
        "gpu_temp_c": None,
        "gpu_load": None,
        "gpu_fan": None,
        "fan_rpm": None,
        "ram_percent": None,
        "ram_used_gb": None,
        "ram_total_gb": None,
        "cpu_spark": "",
        "gpu_spark": "",
        "line": "",
        "hot": False,
        "warn": False,
        "source": "",
    }


def _parse_sensor_number(raw: str) -> float | None:
    s = str(raw or "").strip()
    if not s or s in ("-", "—"):
        return None
    s = s.replace("°C", "").replace("RPM", "").replace("%", "").replace("GB", "")
    s = s.replace(",", ".").strip()
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None


def _lhm_walk(node: dict, path: str, rows: list[tuple[str, str, float]]) -> None:
    text = str(node.get("Text") or "")
    val_raw = str(node.get("Value") or "")
    p = f"{path}/{text}".strip("/")
    kids = node.get("Children") or []
    if val_raw and val_raw not in ("", "-") and not kids:
        num = _parse_sensor_number(val_raw)
        if num is not None:
            rows.append((p, val_raw, num))
    for c in kids:
        if isinstance(c, dict):
            _lhm_walk(c, p, rows)


def _read_lhm_http(out: dict) -> bool:
    """Optional: read LHM only if user already left its web server running. Never auto-start."""
    try:
        with urlopen(f"http://127.0.0.1:{LHM_PORT}/data.json", timeout=0.8) as resp:  # noqa: S310
            body = resp.read().decode("utf-8", errors="replace")
        if not body or len(body) < 200:
            return False
        data = json.loads(body)
    except Exception:
        return False
    rows: list[tuple[str, str, float]] = []
    if isinstance(data, dict):
        _lhm_walk(data, "", rows)
    if not rows:
        return False

    best_cpu_t: tuple[int, float] | None = None
    best_gpu_t: tuple[int, float] | None = None
    best_fan: tuple[int, float] | None = None
    for path, _raw, num in rows:
        pl = path.lower()
        leaf = pl.rsplit("/", 1)[-1]
        if "/temperatures/" in pl or pl.endswith("/temperatures") or "temperatures/" in pl:
            if "gpu" in pl:
                score = 3 if "core" in leaf and "hot" not in leaf else 2
                if best_gpu_t is None or score > best_gpu_t[0]:
                    best_gpu_t = (score, num)
            elif "ssd" in pl or "hdd" in pl or "nvme" in pl or "composite" in pl:
                continue
            else:
                score = 0
                if "tctl" in leaf or "tdie" in leaf or "package" in leaf:
                    score = 4
                elif leaf == "cpu" or leaf.startswith("cpu "):
                    score = 3
                elif "core" in leaf and "cpu" in pl:
                    score = 2
                elif "cpu" in pl:
                    score = 1
                if score and (best_cpu_t is None or score > best_cpu_t[0]):
                    best_cpu_t = (score, num)
        if "/load/" in pl:
            if "cpu total" in leaf:
                out["cpu_load"] = round(num, 0)
            elif leaf == "gpu core" or (leaf.endswith("gpu core") and "memory" not in leaf):
                out["gpu_load"] = round(num, 0)
            elif leaf == "memory" and "total memory" in pl:
                out["ram_percent"] = round(num, 0)
            elif leaf == "memory" and "virtual memory" in pl and out.get("ram_percent") is None:
                out["ram_percent"] = round(num, 0)
        if "/fans/" in pl and ("rpm" in _raw.lower() or num >= 100):
            if num <= 0:
                continue
            score = 3 if "cpu fan" in leaf else (1 if "gpu" in pl else 2)
            if best_fan is None or score > best_fan[0]:
                best_fan = (score, num)

    if best_cpu_t:
        out["cpu_temp_c"] = round(best_cpu_t[1], 0)
    if best_gpu_t:
        out["gpu_temp_c"] = round(best_gpu_t[1], 0)
    if best_fan:
        out["fan_rpm"] = int(best_fan[1])
    out["source"] = "LHM"
    return out.get("cpu_temp_c") is not None or out.get("gpu_temp_c") is not None


def _read_ram_cpu_psutil(out: dict) -> None:
    try:
        import psutil  # type: ignore
    except Exception:
        return
    try:
        if out.get("cpu_load") is None:
            out["cpu_load"] = round(float(psutil.cpu_percent(interval=None)), 0)
    except Exception:
        pass
    try:
        vm = psutil.virtual_memory()
        if out.get("ram_percent") is None:
            out["ram_percent"] = round(float(vm.percent), 0)
        out["ram_used_gb"] = round(vm.used / (1024 ** 3), 1)
        out["ram_total_gb"] = round(vm.total / (1024 ** 3), 1)
    except Exception:
        pass


def _read_gpu_nvml(out: dict) -> bool:
    global _nvml_ok
    try:
        import pynvml  # type: ignore
    except Exception:
        _nvml_ok = False
        return False
    try:
        if _nvml_ok is False:
            return False
        pynvml.nvmlInit()
        _nvml_ok = True
        handle = pynvml.nvmlDeviceGetHandleByIndex(0)
        if out.get("gpu_temp_c") is None:
            out["gpu_temp_c"] = int(pynvml.nvmlDeviceGetTemperature(handle, pynvml.NVML_TEMPERATURE_GPU))
        if out.get("gpu_load") is None:
            util = pynvml.nvmlDeviceGetUtilizationRates(handle)
            out["gpu_load"] = int(util.gpu)
        try:
            fan = int(pynvml.nvmlDeviceGetFanSpeed(handle))
            if fan > 0 and out.get("gpu_fan") is None:
                out["gpu_fan"] = fan
        except Exception:
            pass
        if not out.get("source"):
            out["source"] = "NVML"
        return True
    except Exception:
        _nvml_ok = False
        return False


def _read_gpu_nvidia_smi(out: dict) -> bool:
    try:
        r = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=temperature.gpu,utilization.gpu,fan.speed",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=2.5,
            creationflags=(
                getattr(subprocess, "CREATE_NO_WINDOW", 0)
                if platform.system() == "Windows"
                else 0
            ),
        )
    except Exception:
        return False
    if r.returncode != 0 or not (r.stdout or "").strip():
        return False
    line = (r.stdout or "").strip().splitlines()[0]
    parts = [p.strip() for p in line.split(",")]
    if len(parts) < 2:
        return False
    try:
        if out.get("gpu_temp_c") is None and parts[0] and parts[0] not in ("N/A", "[N/A]"):
            out["gpu_temp_c"] = int(float(parts[0]))
        if out.get("gpu_load") is None and parts[1] and parts[1] not in ("N/A", "[N/A]"):
            out["gpu_load"] = int(float(parts[1]))
        if len(parts) > 2 and parts[2] and parts[2] not in ("N/A", "[N/A]", "0"):
            if out.get("gpu_fan") is None:
                out["gpu_fan"] = int(float(parts[2]))
        if not out.get("source"):
            out["source"] = "nvidia-smi"
        return out.get("gpu_temp_c") is not None or out.get("gpu_load") is not None
    except Exception:
        return False


def _format_hw_line(hw: dict) -> tuple[str, bool, bool]:
    parts: list[str] = []
    cpu_t = hw.get("cpu_temp_c")
    cpu_l = hw.get("cpu_load")
    cpu_spark = str(hw.get("cpu_spark") or "")
    if cpu_t is not None:
        parts.append(f"CPU {int(cpu_t)}°" + (f" {cpu_spark}" if cpu_spark else ""))
    elif cpu_l is not None:
        parts.append(f"CPU {int(cpu_l)}%" + (f" {cpu_spark}" if cpu_spark else ""))
    gpu_t = hw.get("gpu_temp_c")
    gpu_l = hw.get("gpu_load")
    gpu_spark = str(hw.get("gpu_spark") or "")
    if gpu_t is not None and gpu_l is not None:
        parts.append(f"GPU {int(gpu_t)}°" + (f" {gpu_spark}" if gpu_spark else "") + f" {int(gpu_l)}%")
    elif gpu_t is not None:
        parts.append(f"GPU {int(gpu_t)}°" + (f" {gpu_spark}" if gpu_spark else ""))
    elif gpu_l is not None:
        parts.append(f"GPU {int(gpu_l)}%" + (f" {gpu_spark}" if gpu_spark else ""))
    ram = hw.get("ram_percent")
    if ram is not None:
        parts.append(f"RAM {int(ram)}%")
    fan_rpm = hw.get("fan_rpm")
    gpu_fan = hw.get("gpu_fan")
    if fan_rpm is not None and int(fan_rpm) > 0:
        parts.append(f"FAN {int(fan_rpm)}")
    elif gpu_fan is not None and int(gpu_fan) > 0:
        parts.append(f"FAN {int(gpu_fan)}%")

    hot = False
    warn = False
    if cpu_t is not None:
        if float(cpu_t) >= HW_CPU_HOT_C:
            hot = True
        elif float(cpu_t) >= HW_WARN_C:
            warn = True
    if gpu_t is not None:
        if float(gpu_t) >= HW_GPU_HOT_C:
            hot = True
        elif float(gpu_t) >= HW_WARN_C:
            warn = True
    return " · ".join(parts), hot, warn


def collect_hw_stats() -> dict:
    out = _hw_empty()
    got_lhm = False
    try:
        got_lhm = _read_lhm_http(out)
    except Exception:
        got_lhm = False
    _read_ram_cpu_psutil(out)
    if out.get("gpu_temp_c") is None or out.get("gpu_load") is None:
        if not _read_gpu_nvml(out):
            _read_gpu_nvidia_smi(out)
    if not got_lhm and not out.get("source"):
        out["source"] = "psutil"
    cpu_v = out.get("cpu_temp_c")
    if cpu_v is None:
        cpu_v = out.get("cpu_load")
    if cpu_v is not None:
        _cpu_hist.append(float(cpu_v))
    gpu_v = out.get("gpu_temp_c")
    if gpu_v is None:
        gpu_v = out.get("gpu_load")
    if gpu_v is not None:
        _gpu_hist.append(float(gpu_v))
    # Temps use 30–90°C scale; load% still readable on same bars.
    out["cpu_spark"] = _sparkline(_cpu_hist, 30.0, 90.0)
    out["gpu_spark"] = _sparkline(_gpu_hist, 30.0, 90.0)
    out["cpu_hist"] = [round(float(x), 1) for x in list(_cpu_hist)[-14:]]
    out["gpu_hist"] = [round(float(x), 1) for x in list(_gpu_hist)[-14:]]
    line, hot, warn = _format_hw_line(out)
    out["line"] = line
    out["hot"] = hot
    out["warn"] = warn
    return out

_APP_PROC_MAP = {
    "telegram.exe": "telegram",
    "discord.exe": "discord",
    "chrome.exe": "chrome",
    "steam.exe": "steam",
    "faceit.exe": "faceit",
    "faceitclient.exe": "faceit",
    "cs2.exe": "cs2",
    "tslgame.exe": "pubg",
    "cursor.exe": "cursor",
}
_running_apps_cache: list[str] = []
_running_apps_ts: float = 0.0
_tg_bot_active: bool = False


def collect_running_apps() -> list[str]:
    global _running_apps_cache, _running_apps_ts
    now = time.time()
    if (now - _running_apps_ts) < 4.0:
        return list(_running_apps_cache)
    found: set[str] = set()
    try:
        import psutil  # type: ignore
        for proc in psutil.process_iter(["name"]):
            nm = str((proc.info or {}).get("name") or "").lower()
            key = _APP_PROC_MAP.get(nm)
            if key:
                found.add(key)
    except Exception:
        pass
    _running_apps_cache = sorted(found)
    _running_apps_ts = now
    return list(_running_apps_cache)


def get_audio_cached() -> dict:
    with _sys_lock:
        return dict(_audio_cache)


def _refresh_sys_cache() -> None:
    global _last_volume, _muted, _audio_cache, _hw_cache
    _com_init()
    try:
        if platform.system() == "Windows":
            real = _get_volume_windows()
            if real is not None:
                _last_volume = real
            m = _get_mute_windows()
            if m is not None:
                _muted = m
    except Exception:
        pass
    try:
        audio = get_audio_payload()
    except Exception:
        audio = None
    ips = lan_ips()
    disk = disk_free_gb()
    try:
        hw = collect_hw_stats()
    except Exception:
        hw = _hw_empty()
    try:
        net = net_rates()
    except Exception:
        net = {"up_kbps": 0.0, "down_kbps": 0.0}
    try:
        disks = disks_payload()
    except Exception:
        disks = []
    running_apps = collect_running_apps()
    with _sys_lock:
        if audio:
            _audio_cache = audio
        _sys_meta["ips"] = ips
        _sys_meta["disk_free_gb"] = disk
        _sys_meta["hostname"] = socket.gethostname()
        _sys_meta["net"] = net
        _sys_meta["disks"] = disks
        _sys_meta["running_apps"] = running_apps
        _hw_cache = hw


_sys_wake = threading.Event()
_refresh_lock = threading.Lock()


def request_refresh() -> None:
    """Ask the sys worker to re-read audio/hw now (keeps COM work off HTTP threads)."""
    _sys_wake.set()


def _sys_worker() -> None:
    time.sleep(0.3)
    _com_init()
    # Prime CPU% baseline for psutil
    try:
        import psutil  # type: ignore

        psutil.cpu_percent(interval=None)
    except Exception:
        pass
    while True:
        try:
            with _refresh_lock:
                _refresh_sys_cache()
            _maybe_bump_state()
        except Exception:
            pass
        _sys_wake.wait(2.0)
        _sys_wake.clear()


def start_sys_worker() -> None:
    global _sys_thread_started
    if _sys_thread_started:
        return
    _sys_thread_started = True
    th = threading.Thread(target=_sys_worker, name="sys-cache", daemon=True)
    th.start()


def status_payload() -> dict:
    """Fast path: only memory caches. Safe for concurrent tablet polls."""
    try:
        np = get_now_playing()
    except Exception:
        np = dict(_EMPTY_NP)
    with _sys_lock:
        audio = dict(_audio_cache)
        meta = dict(_sys_meta)
        hw = dict(_hw_cache)
    with _state_cond:
        rev = _state_rev
    return {
        "ok": True,
        "rev": rev,
        "hostname": meta.get("hostname") or socket.gethostname(),
        "os": meta.get("os") or "",
        "python": meta.get("python") or "",
        "ips": meta.get("ips") or [],
        "disk_free_gb": meta.get("disk_free_gb"),
        "uptime_sec": int(time.time() - STARTED_AT),
        "platform": platform.system().lower(),
        "volume": _last_volume,
        "muted": _muted,
        "now_playing": np,
        "audio": audio,
        "hw": hw,
        "net": meta.get("net") or {"up_kbps": 0.0, "down_kbps": 0.0},
        "disks": meta.get("disks") or [],
        "running_apps": meta.get("running_apps") or [],
        "tg_bot": _tg_bot_active,
    }


# Home address for POWER card (loaded from local .power_config.json — never committed).
def _load_power_config() -> dict:
    cfg_path = ROOT / ".power_config.json"
    if cfg_path.exists():
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


_POWER_CFG = _load_power_config()
POWER_STREET = os.environ.get("IPAD_DECK_POWER_STREET", str(_POWER_CFG.get("street") or ""))
POWER_HOUSE = os.environ.get("IPAD_DECK_POWER_HOUSE", str(_POWER_CFG.get("house") or ""))
POWER_CITY = os.environ.get("IPAD_DECK_POWER_CITY", str(_POWER_CFG.get("city") or "м. Київ"))
POWER_GROUP = os.environ.get("IPAD_DECK_POWER_GROUP", str(_POWER_CFG.get("group") or "46.1"))
_dtek_cache: dict = {"t": 0.0, "data": None}
_dtek_lock = threading.Lock()

try:
    from curl_cffi import requests as cffi_requests  # type: ignore
except ImportError:  # pragma: no cover
    cffi_requests = None


def _http_text(url: str, data: bytes | None = None, headers: dict | None = None, timeout: float = 12.0) -> tuple[int, str, dict]:
    hdrs = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "application/json,text/javascript,*/*;q=0.1",
    }
    if headers:
        hdrs.update(headers)
    jar = CookieJar()
    opener = build_opener(HTTPCookieProcessor(jar))
    req = Request(url, data=data, headers=hdrs, method="POST" if data is not None else "GET")
    try:
        with opener.open(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            return int(getattr(resp, "status", 200) or 200), body, {k.lower(): v for k, v in resp.headers.items()}
    except HTTPError as e:
        body = e.read().decode("utf-8", errors="replace") if e.fp else ""
        return int(e.code), body, {}
    except (URLError, TimeoutError, OSError) as e:
        return 0, str(e), {}


def _mins_hhmm(mins: int) -> str:
    mins = max(0, min(24 * 60, int(mins)))
    return f"{mins // 60:02d}:{mins % 60:02d}"


def _dtek_hour_map_to_labels(hour_map: dict | None) -> list[str]:
    """Convert DTEK hour map (1..24 → yes/no/first/second) into HH:MM–HH:MM labels."""
    if not isinstance(hour_map, dict):
        return []
    segs: list[tuple[int, int]] = []
    for h in range(1, 25):
        v = str(hour_map.get(str(h), hour_map.get(h, "yes")) or "yes").lower()
        start = (h - 1) * 60
        if v == "no":
            segs.append((start, start + 60))
        elif v == "first":
            segs.append((start, start + 30))
        elif v in ("second", "last"):
            segs.append((start + 30, start + 60))
    if not segs:
        return []
    merged = [segs[0]]
    for a, b in segs[1:]:
        if a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return [f"{_mins_hhmm(a)}–{_mins_hhmm(b)}" for a, b in merged]


def _dtek_pick_house(data: dict) -> tuple[str | None, dict | None]:
    if not isinstance(data, dict) or not POWER_HOUSE:
        return None, None
    raw = POWER_HOUSE.strip()
    norm = raw.replace(" ", "").replace("/", "").lower()
    candidates = [raw, raw.replace("/", ""), raw.replace("/", "").lower(), raw.replace("/", "").upper()]
    for key in candidates:
        if key in data and isinstance(data[key], dict):
            return key, data[key]
    for k, v in data.items():
        if isinstance(v, dict) and str(k).replace(" ", "").replace("/", "").lower() == norm:
            return str(k), v
    return None, None


def _dtek_day_sched(fact: dict, group: str, which: str) -> dict:
    out = {
        "which": which,
        "date": "",
        "labels": [],
        "text": "немає слотів у DTEK",
        "source": "DTEK",
        "group": group,
    }
    data = (fact or {}).get("data") if isinstance(fact, dict) else None
    if not isinstance(data, dict) or not data:
        return out
    gkey = "GPV" + str(group).replace("GPV", "")
    today_ts = str((fact or {}).get("today") or "")
    items = sorted(((str(ts), groups) for ts, groups in data.items()), key=lambda x: int(x[0]) if str(x[0]).isdigit() else 0)
    chosen = None
    if which == "today" and today_ts and today_ts in data:
        chosen = (today_ts, data[today_ts])
    elif which == "tomorrow" and today_ts and today_ts.isdigit():
        tom_ts = str(int(today_ts) + 86400)
        if tom_ts in data:
            chosen = (tom_ts, data[tom_ts])
    if chosen is None:
        # fallback: first / second chronologically
        if which == "today" and items:
            chosen = items[0]
        elif which == "tomorrow" and len(items) > 1:
            chosen = items[1]
    if not chosen:
        return out
    ts, groups = chosen
    if ts.isdigit():
        try:
            out["date"] = time.strftime("%Y-%m-%d", time.gmtime(int(ts) + 3 * 3600))
        except (OverflowError, OSError, ValueError):
            out["date"] = ""
    hour_map = None
    if isinstance(groups, dict):
        hour_map = groups.get(gkey) or groups.get(group) or groups.get("GPV" + group)
    labels = _dtek_hour_map_to_labels(hour_map if isinstance(hour_map, dict) else None)
    out["labels"] = labels
    out["text"] = " · ".join(labels[:3]) if labels else ("без відключень" if hour_map else "немає слотів у DTEK")
    return out


def fetch_dtek_power() -> dict:
    """DTEK Kyiv address status + fact schedule (today/tomorrow) via AJAX.

    Uses curl_cffi Chrome impersonation to clear Incapsula/WAF.
    """
    now = time.time()
    with _dtek_lock:
        if _dtek_cache["data"] is not None and (now - float(_dtek_cache["t"])) < 90:
            return dict(_dtek_cache["data"])

    out: dict = {
        "ok": False,
        "error": "dtek_unavailable",
        "group": POWER_GROUP,
        "street": POWER_STREET,
        "house": POWER_HOUSE,
    }
    if cffi_requests is None:
        out["error"] = "dtek_missing_curl_cffi"
        with _dtek_lock:
            _dtek_cache["t"] = now
            _dtek_cache["data"] = out
        return out

    base = "https://www.dtek-kem.com.ua"
    try:
        sess = cffi_requests.Session(impersonate="chrome124")
        page = sess.get(base + "/ua/shutdowns", timeout=25)
        html = page.text or ""
        if page.status_code != 200 or len(html) < 2000 or "csrf-token" not in html.lower():
            out["error"] = "dtek_blocked"
            with _dtek_lock:
                _dtek_cache["t"] = now
                _dtek_cache["data"] = out
            return out
        m = re.search(r'name="csrf-token"\s+content="([^"]+)"', html, re.I)
        if not m:
            m = re.search(r'content="([^"]+)"\s+name="csrf-token"', html, re.I)
        csrf = m.group(1) if m else ""
        form = urlencode(
            {
                "method": "getHomeNum",
                "data[0][name]": "city",
                "data[0][value]": POWER_CITY,
                "data[1][name]": "street",
                "data[1][value]": POWER_STREET,
                "data[2][name]": "updateFact",
                "data[2][value]": str(int(now)),
            }
        )
        headers = {
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "X-Requested-With": "XMLHttpRequest",
            "Referer": base + "/ua/shutdowns",
            "Origin": base,
            "Accept": "application/json, text/javascript, */*; q=0.01",
        }
        if csrf:
            headers["X-CSRF-Token"] = csrf
        resp = sess.post(base + "/ua/ajax", data=form, headers=headers, timeout=25)
        payload = resp.json() if resp.status_code == 200 else {}
    except Exception as e:
        out["error"] = f"dtek_http:{type(e).__name__}"
        with _dtek_lock:
            _dtek_cache["t"] = now
            _dtek_cache["data"] = out
        return out

    data = payload.get("data") if isinstance(payload, dict) else None
    fact = payload.get("fact") if isinstance(payload, dict) else {}
    house_key, house = _dtek_pick_house(data if isinstance(data, dict) else {})
    group = POWER_GROUP
    reason = ""
    restore = ""
    current_off = False
    emergency = False
    if isinstance(house, dict):
        groups = house.get("sub_type_reason") or []
        if isinstance(groups, str):
            groups = [groups]
        if groups:
            group = str(groups[0]).replace("GPV", "") or POWER_GROUP
        reason = str(house.get("sub_type") or house.get("reason") or "")
        restore = str(house.get("end_date") or "")
        msg = json.dumps(house, ensure_ascii=False).lower()
        # Only treat as emergency when DTEK text says so — numeric type codes are sticky/noisy.
        if ("аварій" in msg) or ("екстрень" in msg) or ("экстрен" in msg):
            emergency = True
        if "відсутня електроенергія" in msg or "немає напруги" in msg:
            current_off = True
        elif emergency and ("відключен" in msg):
            current_off = True

    today_sched = _dtek_day_sched(fact if isinstance(fact, dict) else {}, group, "today")
    tomorrow_sched = _dtek_day_sched(fact if isinstance(fact, dict) else {}, group, "tomorrow")
    # Persist labels also as slots for older clients
    slots = [{"label": x} for x in (today_sched.get("labels") or [])]

    out = {
        "ok": True,
        "group": group,
        "current_off": current_off,
        "emergency": emergency,
        "reason": reason,
        "restore": restore,
        "street": POWER_STREET,
        "house": house_key or POWER_HOUSE,
        "fact_update": (fact or {}).get("update") if isinstance(fact, dict) else "",
        "today_sched": today_sched,
        "tomorrow_sched": tomorrow_sched,
        "slots": slots,
        "source": "DTEK",
    }
    with _dtek_lock:
        _dtek_cache["t"] = now
        _dtek_cache["data"] = out
    return out


# ===== CS LIVE (Twitch / Kick whitelist → HLS for iPad) =====
TWITCH_GQL_CLIENT_ID = "kimne78kx3ncx6brgo4mv6wki5h1ko"
CS_PRESETS: list[dict] = [
    {"id": "ua_main", "group": "ua", "platform": "twitch", "login": "cs2_maincast", "label": "Maincast"},
    {"id": "ua_main2", "group": "ua", "platform": "twitch", "login": "cs2_maincast2", "label": "Maincast 2"},
    {"id": "ua_streamcast", "group": "ua", "platform": "twitch", "login": "streamcast_cs", "label": "Streamcast"},
    {"id": "ru_bysl4m", "group": "ru", "platform": "twitch", "login": "bysl4m", "label": "bysl4m"},
    {"id": "ru_leniniw", "group": "ru", "platform": "twitch", "login": "leniniw", "label": "leniniw"},
    {"id": "ru_inkmate0", "group": "ru", "platform": "twitch", "login": "inkmate0", "label": "inkmate0"},
    {"id": "ru_aunkere", "group": "ru", "platform": "twitch", "login": "aunkere", "label": "aunkere"},
    {"id": "kick_leniniw", "group": "kick", "platform": "kick", "login": "leniniw", "label": "leniniw"},
    {"id": "kick_petrov", "group": "kick", "platform": "kick", "login": "petrov1ch_cast", "label": "petrov1ch"},
]
_cs_status_lock = threading.Lock()
_cs_status_cache: dict = {"t": 0.0, "data": None}
_cs_stream_lock = threading.Lock()
_cs_stream_session = None
_cs_watch_lock = threading.Lock()
_cs_watch_cache: dict[str, dict] = {}


def _cs_presets_for_group(group: str) -> list[dict]:
    g = (group or "live").strip().lower()
    if g == "live":
        return list(CS_PRESETS)
    return [p for p in CS_PRESETS if p.get("group") == g]


def _twitch_is_live(login: str) -> bool:
    body = json.dumps(
        {
            "query": "query($login: String!) { user(login: $login) { stream { id } } }",
            "variables": {"login": login},
        }
    ).encode("utf-8")
    req = Request(
        "https://gql.twitch.tv/gql",
        data=body,
        headers={
            "Client-ID": TWITCH_GQL_CLIENT_ID,
            "Content-Type": "application/json",
            "User-Agent": "ipad-deck-hub/1.0",
        },
        method="POST",
    )
    try:
        with urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        user = ((data or {}).get("data") or {}).get("user") or {}
        return bool(user.get("stream"))
    except Exception:
        return False


def _kick_is_live(login: str) -> bool:
    url = f"https://kick.com/api/v2/channels/{login}"
    req = Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept": "application/json",
        },
        method="GET",
    )
    try:
        with urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        ls = data.get("livestream") if isinstance(data, dict) else None
        return bool(ls)
    except Exception:
        return False


def _preset_is_live(preset: dict) -> bool:
    platform = str(preset.get("platform") or "")
    login = str(preset.get("login") or "")
    if not login:
        return False
    if platform == "twitch":
        return _twitch_is_live(login)
    if platform == "kick":
        return _kick_is_live(login)
    return False


def cs_status_payload(group: str = "live", force: bool = False) -> dict:
    """Who from the whitelist is currently live (cached ~25s unless force)."""
    now = time.time()
    g = (group or "live").strip().lower()
    with _cs_status_lock:
        cached = _cs_status_cache.get("data")
        if (
            not force
            and cached
            and (now - float(_cs_status_cache.get("t") or 0)) < 25
            and cached.get("group") == g
        ):
            return cached

    presets = _cs_presets_for_group(g)
    by_id: dict[str, dict] = {}

    def _check(p: dict) -> dict:
        live = _preset_is_live(p)
        return {
            "id": p["id"],
            "group": p["group"],
            "platform": p["platform"],
            "login": p["login"],
            "label": p.get("label") or p["login"],
            "live": live,
        }

    with ThreadPoolExecutor(max_workers=min(10, max(1, len(presets)))) as pool:
        futs = {pool.submit(_check, p): p["id"] for p in presets}
        for fut in as_completed(futs):
            try:
                row = fut.result()
            except Exception:
                pid = futs[fut]
                src = next((x for x in presets if x["id"] == pid), None) or {}
                row = {
                    "id": pid,
                    "group": src.get("group"),
                    "platform": src.get("platform"),
                    "login": src.get("login"),
                    "label": src.get("label") or src.get("login"),
                    "live": False,
                }
            by_id[row["id"]] = row

    channels = [by_id[p["id"]] for p in presets if p["id"] in by_id]
    first_live = next((c for c in channels if c.get("live")), None)

    out = {
        "ok": True,
        "group": g,
        "channels": channels,
        "live_count": sum(1 for c in channels if c.get("live")),
        "first": first_live,
        "t": int(now),
    }
    with _cs_status_lock:
        _cs_status_cache["t"] = now
        _cs_status_cache["data"] = out
    return out


def _ensure_crypto_for_streamlink() -> None:
    """Windows Smart App Control often blocks pycryptodome *.pyd (Bad Image).
    Prefer a cryptography-backed Crypto shim so streamlink can import."""
    # On Windows always load our shim first — probing the real .pyd pops Bad Image.
    if sys.platform.startswith("win"):
        shim = str((ROOT / "tools" / "crypto_shim").resolve())
        if shim not in sys.path:
            sys.path.insert(0, shim)
        for name in list(sys.modules):
            if name == "Crypto" or name.startswith("Crypto."):
                del sys.modules[name]
        from Crypto.Hash import SHA256 as _SHA256  # noqa: F401

        _SHA256.new(b"t").digest()
        return
    try:
        from Crypto.Hash import SHA256 as _SHA256

        _SHA256.new(b"t").digest()
        return
    except Exception:
        pass
    shim = str((ROOT / "tools" / "crypto_shim").resolve())
    if shim not in sys.path:
        sys.path.insert(0, shim)
    for name in list(sys.modules):
        if name == "Crypto" or name.startswith("Crypto."):
            del sys.modules[name]
    from Crypto.Hash import SHA256 as _SHA256  # noqa: F401

    _SHA256.new(b"t").digest()


def _streamlink_session():
    global _cs_stream_session
    with _cs_stream_lock:
        if _cs_stream_session is not None:
            return _cs_stream_session
        _ensure_crypto_for_streamlink()
        try:
            from streamlink import Streamlink
        except ImportError as exc:
            raise RuntimeError("streamlink not installed") from exc
        session = Streamlink()
        try:
            session.set_option("twitch-disable-ads", True)
        except Exception:
            pass
        _cs_stream_session = session
        return session


def _stream_page_url(platform: str, login: str) -> str:
    if platform == "kick":
        return f"https://kick.com/{login}"
    return f"https://www.twitch.tv/{login}"


def _pick_stream_url(streams: dict) -> str | None:
    if not streams:
        return None
    # Prefer 480p for old iPad via hub proxy; 360p next if missing.
    prefer = (
        "480p30",
        "480p",
        "360p30",
        "360p",
        "720p30",
        "720p",
        "worst",
        "best",
    )
    stream = None
    for key in prefer:
        if key in streams:
            stream = streams[key]
            break
    if stream is None:
        # first non-audio
        for key, val in streams.items():
            if "audio" in str(key).lower():
                continue
            stream = val
            break
    if stream is None:
        stream = next(iter(streams.values()), None)
    if stream is None:
        return None
    url = getattr(stream, "url", None)
    if url:
        return str(url)
    try:
        return str(stream.to_url())
    except Exception:
        return None


def _pick_bandwidth_from_master(master_text: str, master_url: str) -> str | None:
    """Pick ~480p variant from an HLS master playlist; fallback to first media URL."""
    lines = [ln.strip() for ln in master_text.splitlines() if ln.strip()]
    candidates: list[tuple[int, str]] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("#EXT-X-STREAM-INF:"):
            bw = 0
            m = re.search(r"BANDWIDTH=(\d+)", line)
            if m:
                bw = int(m.group(1))
            res = ""
            rm = re.search(r"RESOLUTION=(\d+x\d+)", line)
            if rm:
                res = rm.group(1)
            if i + 1 < len(lines) and not lines[i + 1].startswith("#"):
                uri = urljoin(master_url, lines[i + 1])
                height = 0
                if "x" in res:
                    try:
                        height = int(res.split("x", 1)[1])
                    except ValueError:
                        height = 0
                # Score: prefer ~480, then 360, then lower distance to 480
                score = abs(height - 480) if height else abs(bw - 1_500_000)
                candidates.append((score, uri))
                i += 2
                continue
        i += 1
    if candidates:
        candidates.sort(key=lambda t: t[0])
        return candidates[0][1]
    # Already a media playlist
    if any(ln.startswith("#EXTINF") for ln in lines):
        return master_url
    return None


def _resolve_twitch_hls(login: str) -> str | None:
    """Resolve Twitch channel → HLS URL without pycryptodome/streamlink."""
    # Keep the query free of unused variables — Twitch GQL rejects them.
    query = (
        "query($login: String!, $playerType: String!, $platform: String!) {"
        "  streamPlaybackAccessToken("
        "    channelName: $login,"
        "    params: {platform: $platform, playerBackend: \"mediaplayer\", playerType: $playerType}"
        "  ) { value signature }"
        "}"
    )
    body = json.dumps(
        {
            "query": query,
            "variables": {
                "login": login,
                "playerType": "site",
                "platform": "web",
            },
        }
    ).encode("utf-8")
    req = Request(
        "https://gql.twitch.tv/gql",
        data=body,
        headers={
            "Client-ID": TWITCH_GQL_CLIENT_ID,
            "Content-Type": "application/json",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Device-ID": "ipaddeckhub00000000000000000001",
        },
        method="POST",
    )
    try:
        with urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception:
        return None
    token_obj = ((data or {}).get("data") or {}).get("streamPlaybackAccessToken") or {}
    token = token_obj.get("value")
    sig = token_obj.get("signature")
    if not token or not sig:
        return None
    master = (
        f"https://usher.ttvnw.net/api/channel/hls/{quote(login, safe='')}.m3u8?"
        + urlencode(
            {
                "sig": sig,
                "token": token,
                "allow_source": "true",
                "allow_audio_only": "true",
                "fast_bread": "true",
                "playlist_include_framerate": "true",
            }
        )
    )
    code, raw, _ = _cs_http_get(master, timeout=10.0)
    if code != 200 or not raw:
        return master
    text = raw.decode("utf-8", errors="replace")
    picked = _pick_bandwidth_from_master(text, master)
    return picked or master


def resolve_cs_stream(preset: dict) -> dict:
    platform = str(preset.get("platform") or "twitch")
    login = str(preset.get("login") or "")
    detail = ""

    # Twitch: native GQL/usher first (avoids blocked pycryptodome).
    if platform == "twitch":
        try:
            url = _resolve_twitch_hls(login)
            if url:
                return {
                    "ok": True,
                    "url": url,
                    "id": preset.get("id"),
                    "group": preset.get("group"),
                    "login": login,
                    "platform": platform,
                    "label": preset.get("label") or login,
                    "via": "twitch_gql",
                }
        except Exception as exc:  # noqa: BLE001
            detail = str(exc)[:120]

    page = _stream_page_url(platform, login)
    try:
        session = _streamlink_session()
        streams = session.streams(page)
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "error": "resolve_fail",
            "detail": (detail + " | " if detail else "") + str(exc)[:160],
            "id": preset.get("id"),
            "login": login,
            "platform": platform,
        }
    url = _pick_stream_url(streams or {})
    if not url:
        return {
            "ok": False,
            "error": "offline",
            "id": preset.get("id"),
            "login": login,
            "platform": platform,
            "label": preset.get("label") or login,
            "detail": detail or None,
        }
    return {
        "ok": True,
        "url": url,
        "id": preset.get("id"),
        "group": preset.get("group"),
        "login": login,
        "platform": platform,
        "label": preset.get("label") or login,
        "via": "streamlink",
    }


def _b64url_encode(s: str) -> str:
    return base64.urlsafe_b64encode(s.encode("utf-8")).decode("ascii").rstrip("=")


def _b64url_decode(s: str) -> str:
    pad = "=" * (-len(s) % 4)
    return base64.urlsafe_b64decode((s or "") + pad).decode("utf-8", errors="replace")


def _cs_http_get(url: str, timeout: float = 12.0) -> tuple[int, bytes, str]:
    req = Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            "Accept": "*/*",
        },
        method="GET",
    )
    try:
        with urlopen(req, timeout=timeout) as resp:
            data = resp.read()
            ctype = str(resp.headers.get("Content-Type") or "")
            return int(resp.status), data, ctype
    except HTTPError as exc:
        try:
            body = exc.read()
        except Exception:
            body = b""
        return int(getattr(exc, "code", 502) or 502), body, ""
    except Exception:
        return 0, b"", ""


def _rewrite_m3u8(text: str, base_url: str) -> str:
    """Point every media URI in the playlist back through the hub proxy."""
    def _proxy_attr_uri(match: re.Match[str]) -> str:
        abs_u = urljoin(base_url, match.group(1))
        tok = quote(_b64url_encode(abs_u), safe="")
        return f'URI="/api/cs/fetch?u={tok}"'

    lines_out: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            lines_out.append(line.rstrip("\r"))
            continue
        if stripped.startswith("#"):
            if 'URI="' in line:
                lines_out.append(re.sub(r'URI="([^"]+)"', _proxy_attr_uri, line.rstrip("\r")))
            else:
                lines_out.append(line.rstrip("\r"))
            continue
        abs_url = urljoin(base_url, stripped)
        token = quote(_b64url_encode(abs_url), safe="")
        lines_out.append(f"/api/cs/fetch?u={token}")
    return "\n".join(lines_out) + "\n"


def _cs_watch_key(group: str, preset_id: str | None = None) -> str:
    g = (group or "live").strip().lower()
    pid = (preset_id or "").strip()
    return f"{g}:{pid}" if pid else g


def _store_cs_watch(group: str, result: dict) -> dict:
    g = (group or "live").strip().lower()
    pid = str(result.get("id") or "")
    key = _cs_watch_key(g, pid)
    with _cs_watch_lock:
        _cs_watch_cache[key] = {
            "t": time.time(),
            "upstream": result.get("url"),
            "meta": {
                "id": result.get("id"),
                "login": result.get("login"),
                "label": result.get("label"),
                "platform": result.get("platform"),
                "group": g,
            },
        }
    out = dict(result)
    out["upstream"] = result.get("url")
    out["proxy"] = True
    # iPad plays hub URL — segments rewritten to /api/cs/fetch
    q = f"group={quote(g, safe='')}"
    if pid:
        q += f"&id={quote(pid, safe='')}"
    out["url"] = f"/api/cs/watch.m3u8?{q}"
    return out


def _preset_by_id(preset_id: str) -> dict | None:
    pid = (preset_id or "").strip()
    if not pid:
        return None
    for p in CS_PRESETS:
        if p.get("id") == pid:
            return p
    return None


def cs_play_payload(group: str = "live", preset_id: str | None = None) -> dict:
    """Resolve channel (by id or first live); return hub-proxied HLS path for iPad."""
    g = (group or "live").strip().lower()
    pid = (preset_id or "").strip() or None

    if pid:
        preset = _preset_by_id(pid)
        if not preset:
            return {"ok": False, "error": "bad_id", "group": g, "id": pid}
        if g not in ("live", "") and preset.get("group") != g:
            g = str(preset.get("group") or g)
        result = resolve_cs_stream(preset)
        if result.get("ok") and result.get("url"):
            result["group"] = g
            return _store_cs_watch(g, result)
        return {
            "ok": False,
            "error": str(result.get("error") or "offline"),
            "group": g,
            "id": pid,
            "login": preset.get("login"),
            "label": preset.get("label") or preset.get("login"),
        }

    presets = _cs_presets_for_group(g)
    if not presets:
        return {"ok": False, "error": "bad_group", "group": g}

    # Prefer known-live from status cache when fresh.
    status = cs_status_payload(g)
    ordered = presets
    live_ids = {c["id"] for c in status.get("channels") or [] if c.get("live")}
    if live_ids:
        ordered = [p for p in presets if p["id"] in live_ids] + [
            p for p in presets if p["id"] not in live_ids
        ]

    last_err = "offline"
    for p in ordered:
        if live_ids and p["id"] not in live_ids:
            # Skip known-offline when we have a live set.
            continue
        result = resolve_cs_stream(p)
        if result.get("ok") and result.get("url"):
            result["group"] = g
            return _store_cs_watch(g, result)
        last_err = str(result.get("error") or "offline")

    # If status said someone is live but resolve failed, try full list once.
    if live_ids:
        for p in presets:
            result = resolve_cs_stream(p)
            if result.get("ok") and result.get("url"):
                result["group"] = g
                return _store_cs_watch(g, result)
            last_err = str(result.get("error") or "offline")

    return {"ok": False, "error": last_err, "group": g, "live_count": status.get("live_count", 0)}


def _cs_watch_entry(group: str, preset_id: str | None) -> dict | None:
    g = (group or "live").strip().lower()
    pid = (preset_id or "").strip() or None
    key = _cs_watch_key(g, pid)
    with _cs_watch_lock:
        entry = _cs_watch_cache.get(key)
        if entry:
            return entry
        if pid:
            for _k, v in _cs_watch_cache.items():
                if (v.get("meta") or {}).get("id") == pid:
                    return v
    return None


def cs_watch_m3u8(group: str = "live", preset_id: str | None = None) -> tuple[int, bytes, str]:
    """Serve live playlist via hub. Never block on streamlink during normal HLS polls —
    only re-resolve when the cached upstream URL actually fails (token death)."""
    g = (group or "live").strip().lower()
    pid = (preset_id or "").strip() or None
    key = _cs_watch_key(g, pid)
    entry = _cs_watch_entry(g, pid)
    if not entry or not entry.get("upstream"):
        played = cs_play_payload(g, pid)
        if not played.get("ok"):
            return 404, b"#EXTM3U\n# offline\n", "application/vnd.apple.mpegurl"
        entry = _cs_watch_entry(g, pid)
    upstream = (entry or {}).get("upstream") or ""
    if not upstream:
        return 404, b"#EXTM3U\n", "application/vnd.apple.mpegurl"

    code, data, _ctype = _cs_http_get(upstream, timeout=8.0)
    if code != 200 or not data:
        # Token/playlist died — one resolve, then retry once.
        with _cs_watch_lock:
            _cs_watch_cache.pop(key, None)
        played = cs_play_payload(g, pid)
        if not played.get("ok"):
            return 502, b"#EXTM3U\n# upstream fail\n", "application/vnd.apple.mpegurl"
        entry = _cs_watch_entry(g, pid)
        upstream = (entry or {}).get("upstream") or ""
        if not upstream:
            return 502, b"#EXTM3U\n# upstream fail\n", "application/vnd.apple.mpegurl"
        code, data, _ctype = _cs_http_get(upstream, timeout=8.0)
        if code != 200 or not data:
            return 502, b"#EXTM3U\n# upstream fail\n", "application/vnd.apple.mpegurl"

    text = data.decode("utf-8", errors="replace")
    rewritten = _rewrite_m3u8(text, upstream)
    return 200, rewritten.encode("utf-8"), "application/vnd.apple.mpegurl"


_CS_PROXY_HOST_SUFFIXES = (
    ".ttvnw.net",
    ".twitch.tv",
    ".jtvnw.net",
    ".live-video.net",
    ".kick.com",
    ".cloudfront.net",
    ".akamaized.net",
    ".fastly.net",
    "138.201.201.47",
    "195.189.60.253",
)


def _cs_host_allowed(url: str) -> bool:
    """Only proxy known streaming CDNs — never become an open LAN proxy."""
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    if not host:
        return False
    return any(host == s.lstrip(".") or host.endswith(s) for s in _CS_PROXY_HOST_SUFFIXES)


def cs_fetch_proxy(token: str) -> tuple[int, bytes, str]:
    try:
        upstream = _b64url_decode(token)
    except Exception:
        return 400, b"bad token", "text/plain"
    if not upstream.startswith("http://") and not upstream.startswith("https://"):
        return 400, b"bad url", "text/plain"
    if not _cs_host_allowed(upstream):
        return 403, b"host not allowed", "text/plain"
    code, data, ctype = _cs_http_get(upstream, timeout=15.0)
    if code != 200 or data is None:
        return 502, b"upstream fail", "text/plain"
    low = (ctype or "").lower()
    looks_m3u = (
        "mpegurl" in low
        or "m3u8" in low
        or upstream.lower().split("?", 1)[0].endswith(".m3u8")
        or data[:7] == b"#EXTM3U"
    )
    if looks_m3u:
        text = data.decode("utf-8", errors="replace")
        rewritten = _rewrite_m3u8(text, upstream)
        return 200, rewritten.encode("utf-8"), "application/vnd.apple.mpegurl"
    if not ctype:
        ctype = "application/octet-stream"
    return 200, data, ctype


def fetch_yasno_planned_raw() -> dict:
    """Full Yasno planned-outages JSON (hub proxy for the iPad client)."""
    url = "https://app.yasno.ua/api/blackout-service/public/shutdowns/regions/25/dsos/902/planned-outages"
    code, body, _ = _http_text(url, timeout=12.0)
    if code != 200:
        return {"ok": False, "error": "yasno_http"}
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        return {"ok": False, "error": "yasno_json"}
    if not isinstance(data, dict):
        return {"ok": False, "error": "yasno_shape"}
    # Marker so client can tell error envelopes from real Yasno maps.
    out = {"ok": True, "groups": data}
    return out


def fetch_yasno_probable_raw() -> dict:
    """Full Yasno probable-outages JSON (hub proxy for the iPad client)."""
    url = "https://app.yasno.ua/api/blackout-service/public/shutdowns/probable-outages?regionId=25&dsoId=902"
    code, body, _ = _http_text(url, timeout=12.0)
    if code != 200:
        return {"ok": False, "error": "yasno_http"}
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        return {"ok": False, "error": "yasno_json"}
    if not isinstance(data, dict):
        return {"ok": False, "error": "yasno_shape"}
    return {"ok": True, "data": data}


class DeckHandler(SimpleHTTPRequestHandler):
    # Old iOS Safari often hangs on HTTP/1.1 keep-alive.
    protocol_version = "HTTP/1.0"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(STATIC), **kwargs)

    def log_message(self, fmt: str, *args) -> None:
        if os.environ.get("IPAD_DECK_DEBUG") == "1":
            sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(), fmt % args))

    def _send(self, code: int, data: bytes, content_type: str) -> None:
        try:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, socket.timeout):
            # Tablet went to sleep / switched page mid-response — not an error.
            pass

    def _json(self, code: int, data: dict) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self._send(code, body, "application/json; charset=utf-8")

    def end_headers(self) -> None:
        # Kill caching — iOS "Add to Home Screen" keeps a separate sticky cache.
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        self.send_header("Connection", "close")
        super().end_headers()

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    # ---------- GET ----------
    def _events(self, qs: dict) -> None:
        try:
            since = int((qs.get("rev") or ["0"])[0] or 0)
        except (TypeError, ValueError):
            since = 0
        try:
            timeout_s = float((qs.get("wait") or ["15"])[0] or 15)
        except (TypeError, ValueError):
            timeout_s = 15.0
        timeout_s = min(20.0, max(1.0, timeout_s))
        try:
            self.request.settimeout(timeout_s + 5.0)
        except Exception:
            pass
        deadline = time.time() + timeout_s
        with _state_cond:
            while _state_rev <= since:
                rem = deadline - time.time()
                if rem <= 0:
                    break
                _state_cond.wait(timeout=min(rem, 0.5))
        self._json(200, status_payload())

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        try:
            if path == "/api/ping":
                self._json(200, {"ok": True, "t": int(time.time())})
            elif path == "/api/status":
                self._json(200, status_payload())
            elif path == "/api/events":
                self._events(qs)
            elif path == "/api/cover":
                data, ctype = get_cover()
                if data:
                    self._send(200, data, ctype or "image/jpeg")
                else:
                    self._json(404, {"ok": False, "error": "no cover"})
            elif path == "/api/power/dtek":
                self._json(200, fetch_dtek_power())
            elif path == "/api/power/yasno/planned":
                self._json(200, fetch_yasno_planned_raw())
            elif path == "/api/power/yasno/probable":
                self._json(200, fetch_yasno_probable_raw())
            elif path == "/api/cs/status":
                group = (qs.get("group") or ["live"])[0]
                force = (qs.get("refresh") or ["0"])[0] in ("1", "true", "yes")
                self._json(200, cs_status_payload(group, force))
            elif path == "/api/cs/play":
                group = (qs.get("group") or ["live"])[0]
                preset_id = (qs.get("id") or [""])[0] or None
                self._json(200, cs_play_payload(group, preset_id))
            elif path == "/api/cs/watch.m3u8":
                group = (qs.get("group") or ["live"])[0]
                preset_id = (qs.get("id") or [""])[0] or None
                code, data, ctype = cs_watch_m3u8(group, preset_id)
                self._send(code, data, ctype)
            elif path == "/api/cs/fetch":
                token = (qs.get("u") or [""])[0]
                code, data, ctype = cs_fetch_proxy(token)
                self._send(code, data, ctype)
            elif path.startswith("/api/"):
                self._json(404, {"ok": False, "error": "not found"})
            else:
                super().do_GET()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, socket.timeout):
            pass
        except Exception as exc:  # noqa: BLE001
            self._json(500, {"ok": False, "error": str(exc)[:200]})

    # ---------- POST ----------
    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path != "/api/action":
            self._json(404, {"ok": False, "error": "not found"})
            return
        try:
            length = min(int(self.headers.get("Content-Length", "0") or 0), 64 * 1024)
        except ValueError:
            length = 0
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
            if not isinstance(data, dict):
                raise ValueError
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"ok": False, "error": "bad json"})
            return
        name = str(data.get("name", "")).strip()
        value = data.get("value")
        try:
            if name == "vol_set":
                result = action_vol_set(value if value is not None else 50)
            elif name == "audio_scene":
                result = action_audio_scene(str(value or data.get("scene") or ""))
            elif name == "macro":
                result = action_macro(str(value or ""))
            elif name in ACTIONS:
                result = ACTIONS[name]()
            else:
                self._json(400, {"ok": False, "error": f"unknown action: {name}"})
                return
        except Exception as exc:  # noqa: BLE001
            self._json(500, {"ok": False, "action": name, "error": str(exc)[:200]})
            return
        if name in ("mute", "vol_up", "vol_down", "vol_set", "audio_scene") or name.startswith("media_"):
            _maybe_bump_state()
            request_refresh()
        self._json(200, {"ok": True, "action": name, "result": result, "volume": _last_volume, "muted": _muted})


class DeckServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False  # Windows: reuse lets two hubs bind the same port.
    request_queue_size = 32


def open_firewall_hint(port: int) -> None:
    """Open the live port. An older rule named 'iPad Deck Hub' is stuck on 8080,
    and `netsh add` with that same name is a no-op — so 8787 never got a hole."""
    if platform.system() != "Windows":
        return
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    for p in (port, 8080):
        name = "iPad Deck Hub %s" % p
        try:
            subprocess.run(
                ["netsh", "advfirewall", "firewall", "delete", "rule", "name=%s" % name],
                capture_output=True, text=True, check=False, creationflags=flags,
            )
            subprocess.run(
                [
                    "netsh", "advfirewall", "firewall", "add", "rule",
                    "name=%s" % name, "dir=in", "action=allow",
                    "protocol=TCP", "localport=%s" % p,
                    "profile=private,domain,public", "enable=yes",
                ],
                capture_output=True, text=True, check=False, creationflags=flags,
            )
        except OSError:
            pass


class LegacyPortRedirect(BaseHTTPRequestHandler):
    """Old iPad home-screen icons still point at :8080, where nothing listens."""

    def _go(self) -> None:
        host = (self.headers.get("Host") or "127.0.0.1").split(":")[0] or "127.0.0.1"
        loc = "http://%s:%s%s" % (host, PORT, self.path or "/")
        body = ("Moved to %s\n" % loc).encode("ascii", "replace")
        try:
            self.send_response(302)
            self.send_header("Location", loc)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, socket.timeout):
            pass

    def do_GET(self) -> None:  # noqa: N802
        self._go()

    def do_HEAD(self) -> None:  # noqa: N802
        self._go()

    def log_message(self, fmt: str, *args) -> None:
        return


def start_legacy_redirect(port: int = 8080) -> None:
    if port == PORT:
        return
    try:
        srv = ThreadingHTTPServer((HOST, port), LegacyPortRedirect)
    except OSError as exc:
        print(f"  :{port} redirect skipped ({exc})")
        return
    threading.Thread(target=srv.serve_forever, daemon=True, name="legacy-%s" % port).start()
    print(f"  Legacy:  http://<ip>:{port}/  ->  :{PORT}")


def _tg_load_config() -> dict | None:
    cfg_path = ROOT / ".tg_config.json"
    if not cfg_path.exists():
        return None
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    token = str(data.get("bot_token") or "").strip()
    raw_ids = data.get("allowed_user_ids")
    if raw_ids is None and data.get("allowed_user_id") is not None:
        raw_ids = [data.get("allowed_user_id")]
    allowed: set[int] = set()
    if isinstance(raw_ids, list):
        for x in raw_ids:
            try:
                allowed.add(int(str(x).strip()))
            except (TypeError, ValueError):
                pass
    if not token or not allowed:
        return None
    return {
        "token": token,
        "allowed": allowed,
        "all_monitors": bool(data.get("capture_all_monitors", True)),
    }


def _tg_api_call(token: str, method: str, payload: dict | None = None, timeout: float = 35.0) -> dict | None:
    url = f"https://api.telegram.org/bot{token}/{method}"
    body = json.dumps(payload or {}).encode("utf-8") if payload is not None else b""
    req = Request(
        url,
        data=body if payload is not None else None,
        headers={"Content-Type": "application/json"} if payload is not None else {},
    )
    try:
        with urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception:
        return None


def _tg_send_photo(token: str, chat_id: int, jpeg_bytes: bytes, caption: str = "") -> bool:
    boundary = "----IpadDeckTgBoundary9f3c"
    parts: list[bytes] = []

    def add_field(name: str, val: str) -> None:
        parts.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
                f"{val}\r\n"
            ).encode("utf-8")
        )

    add_field("chat_id", str(chat_id))
    if caption:
        add_field("caption", caption[:1000])
    parts.append(
        (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="photo"; filename="screen.jpg"\r\n'
            "Content-Type: image/jpeg\r\n\r\n"
        ).encode("utf-8")
        + jpeg_bytes
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(parts)
    url = f"https://api.telegram.org/bot{token}/sendPhoto"
    req = Request(
        url,
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    try:
        with urlopen(req, timeout=25.0) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            return bool(data.get("ok"))
    except Exception:
        return False


def _tg_active_window_title() -> str:
    if platform.system() != "Windows":
        return ""
    try:
        import ctypes
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value.strip()
    except Exception:
        return ""


def _tg_capture_screen_jpeg(all_monitors: bool = True) -> bytes | None:
    if platform.system() != "Windows":
        return None
    try:
        import io
        from PIL import ImageGrab
        img = ImageGrab.grab(all_screens=all_monitors)
        if img.mode != "RGB":
            img = img.convert("RGB")
        # Resize only if huge (e.g. dual 4K) so Telegram upload stays instant
        max_w = 1920
        if img.width > max_w:
            new_h = int(img.height * (max_w / float(img.width)))
            img = img.resize((max_w, max(1, new_h)))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=78, optimize=True)
        data = buf.getvalue()
        return data if len(data) > 100 else None
    except Exception:
        return None


def _tg_menu_markup() -> dict:
    return {
        "inline_keyboard": [
            [
                {"text": "📊 Статус ПК", "callback_data": "status"},
                {"text": "📸 Скриншот", "callback_data": "screen"},
            ],
            [
                {"text": "🔒 Блок", "callback_data": "lock"},
                {"text": "😴 Сон", "callback_data": "ask_sleep"},
            ],
            [
                {"text": "🔄 Перезагрузка", "callback_data": "ask_reboot"},
                {"text": "⏻ Выключить", "callback_data": "ask_shutdown"},
            ],
        ]
    }


def _tg_confirm_markup(action_key: str, yes_label: str) -> dict:
    return {
        "inline_keyboard": [
            [
                {"text": yes_label, "callback_data": f"do_{action_key}"},
                {"text": "✖ Отмена", "callback_data": "menu"},
            ]
        ]
    }


def _tg_build_status_text() -> str:
    st = status_payload()
    hw = st.get("hw") or {}
    np = st.get("now_playing") or {}
    net = st.get("net") or {}
    disks = st.get("disks") or []
    lines = [f"🖥 {st.get('hostname', 'PC')}"]
    if hw.get("line"):
        lines.append(f"⚙️ {hw['line']}")
    if net:
        down = float(net.get("down_kbps") or 0)
        up = float(net.get("up_kbps") or 0)
        down_s = f"{down/1024:.1f} MB/s" if down >= 1024 else f"{down:.0f} KB/s"
        up_s = f"{up/1024:.1f} MB/s" if up >= 1024 else f"{up:.0f} KB/s"
        lines.append(f"🌐 ↓{down_s}  ↑{up_s}")
    if disks:
        d_str = " · ".join(f"{d.get('drive','?')} {d.get('free_gb','?')}G" for d in disks)
        lines.append(f"💾 {d_str}")
    vol = st.get("volume", "?")
    muted = " (MUTE)" if st.get("muted") else ""
    lines.append(f"🔊 Громкость: {vol}%{muted}")
    win = _tg_active_window_title()
    if win:
        lines.append(f"🪟 Окно: {win[:90]}")
    if np.get("title"):
        state = "▶️" if np.get("playing") else "⏸"
        artist = f" — {np['artist']}" if np.get("artist") else ""
        lines.append(f"{state} {np['title']}{artist}")
    return "\n".join(lines)


def _tg_exec_power(kind: str) -> str:
    if platform.system() != "Windows":
        return "Только Windows"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if kind == "sleep":
        return action_macro("sleep_pc")
    if kind == "reboot":
        subprocess.Popen(["shutdown", "/r", "/t", "3"], creationflags=flags)
        return "🔄 Перезагрузка через 3 сек"
    if kind == "shutdown":
        subprocess.Popen(["shutdown", "/s", "/t", "3"], creationflags=flags)
        return "⏻ Выключение через 3 сек"
    return "Неизвестная команда"


def _tg_bot_loop(cfg: dict) -> None:
    token = cfg["token"]
    allowed: set[int] = cfg["allowed"]
    all_monitors: bool = cfg["all_monitors"]
    offset = 0
    while True:
        res = _tg_api_call(
            token,
            "getUpdates",
            {"offset": offset, "timeout": 25, "allowed_updates": ["message", "callback_query"]},
            timeout=35.0,
        )
        if not res or not res.get("ok"):
            time.sleep(3.0)
            continue
        for upd in res.get("result") or []:
            offset = max(offset, int(upd.get("update_id", 0)) + 1)
            msg = upd.get("message")
            cb = upd.get("callback_query")
            if msg:
                uid = (msg.get("from") or {}).get("id")
                chat_id = (msg.get("chat") or {}).get("id")
                if uid not in allowed or chat_id is None:
                    continue
                text = str(msg.get("text") or "").strip().lower()
                if text in ("/start", "/menu", "menu", "меню"):
                    _tg_api_call(token, "sendMessage", {
                        "chat_id": chat_id,
                        "text": "Пульт управления ПК готов:",
                        "reply_markup": _tg_menu_markup(),
                    })
                elif text in ("/status", "status", "статус"):
                    _tg_api_call(token, "sendMessage", {
                        "chat_id": chat_id,
                        "text": _tg_build_status_text(),
                        "reply_markup": _tg_menu_markup(),
                    })
                elif text in ("/screen", "screen", "скрин"):
                    jpg = _tg_capture_screen_jpeg(all_monitors)
                    if jpg:
                        win = _tg_active_window_title()
                        _tg_send_photo(token, chat_id, jpg, caption=f"🪟 {win}" if win else "📸 Экран ПК")
                    else:
                        _tg_api_call(token, "sendMessage", {
                            "chat_id": chat_id,
                            "text": "Не удалось снять скриншот (проверь, что сессия Windows активна).",
                            "reply_markup": _tg_menu_markup(),
                        })
            elif cb:
                uid = (cb.get("from") or {}).get("id")
                cb_id = cb.get("id")
                cb_msg = cb.get("message") or {}
                chat_id = (cb_msg.get("chat") or {}).get("id")
                data = str(cb.get("data") or "")
                if uid not in allowed or chat_id is None:
                    continue
                _tg_api_call(token, "answerCallbackQuery", {"callback_query_id": cb_id})
                if data == "menu":
                    _tg_api_call(token, "sendMessage", {
                        "chat_id": chat_id,
                        "text": "Пульт управления ПК:",
                        "reply_markup": _tg_menu_markup(),
                    })
                elif data == "status":
                    _tg_api_call(token, "sendMessage", {
                        "chat_id": chat_id,
                        "text": _tg_build_status_text(),
                        "reply_markup": _tg_menu_markup(),
                    })
                elif data == "screen":
                    jpg = _tg_capture_screen_jpeg(all_monitors)
                    if jpg:
                        win = _tg_active_window_title()
                        _tg_send_photo(token, chat_id, jpg, caption=f"🪟 {win}" if win else "📸 Экран ПК")
                    else:
                        _tg_api_call(token, "sendMessage", {
                            "chat_id": chat_id,
                            "text": "Не удалось снять скриншот.",
                            "reply_markup": _tg_menu_markup(),
                        })
                elif data == "lock":
                    try:
                        action_lock()
                        reply = "🔒 ПК заблокирован"
                    except Exception as exc:
                        reply = f"Ошибка: {exc}"
                    _tg_api_call(token, "sendMessage", {
                        "chat_id": chat_id,
                        "text": reply,
                        "reply_markup": _tg_menu_markup(),
                    })
                elif data == "ask_sleep":
                    _tg_api_call(token, "sendMessage", {
                        "chat_id": chat_id,
                        "text": "Перевести ПК в спящий режим?",
                        "reply_markup": _tg_confirm_markup("sleep", "✅ Да, усыпить"),
                    })
                elif data == "ask_reboot":
                    _tg_api_call(token, "sendMessage", {
                        "chat_id": chat_id,
                        "text": "Перезагрузить ПК?",
                        "reply_markup": _tg_confirm_markup("reboot", "✅ Да, перезагрузить"),
                    })
                elif data == "ask_shutdown":
                    _tg_api_call(token, "sendMessage", {
                        "chat_id": chat_id,
                        "text": "Выключить ПК?",
                        "reply_markup": _tg_confirm_markup("shutdown", "✅ Да, выключить"),
                    })
                elif data in ("do_sleep", "do_reboot", "do_shutdown"):
                    kind = data[3:]
                    try:
                        reply = _tg_exec_power(kind)
                    except Exception as exc:
                        reply = f"Ошибка: {exc}"
                    _tg_api_call(token, "sendMessage", {
                        "chat_id": chat_id,
                        "text": reply,
                        "reply_markup": _tg_menu_markup(),
                    })


def start_tg_bot_worker() -> None:
    global _tg_bot_active
    cfg = _tg_load_config()
    if not cfg:
        _tg_bot_active = False
        print("  TG Bot:  disabled (add .tg_config.json)")
        return
    _tg_bot_active = True
    t = threading.Thread(target=_tg_bot_loop, args=(cfg,), daemon=True, name="tg-bot")
    t.start()
    print(f"  TG Bot:  enabled (users: {len(cfg['allowed'])})")


def main() -> None:
    if not STATIC.exists():
        print(f"Missing static folder: {STATIC}", file=sys.stderr)
        sys.exit(1)

    start_sys_worker()
    start_now_playing_worker()
    start_tg_bot_worker()
    open_firewall_hint(PORT)
    start_legacy_redirect(8080)
    try:
        httpd = DeckServer((HOST, PORT), DeckHandler)
    except OSError as exc:
        print(f"Port {PORT} busy ({exc}). Is another hub running? Use restart-hub.vbs.", file=sys.stderr)
        sys.exit(2)
    ips = lan_ips() or ["127.0.0.1"]

    print("=" * 48)
    print("  iPad Deck Hub")
    print("=" * 48)
    print(f"  Local:   http://127.0.0.1:{PORT}/")
    for ip in ips:
        print(f"  iPad:    http://{ip}:{PORT}/")
    print("  Ctrl+C to stop")
    print("=" * 48)

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
        httpd.server_close()


if __name__ == "__main__":
    main()
