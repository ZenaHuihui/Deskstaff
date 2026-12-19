#!/usr/bin/env python3
"""
Deskstaff · 系统 OS 权限检测、申请与本地控制服务（纯 Python 标准库，零依赖）
-----------------------------------------------------------------------
用途：
  1. 检测并请求 macOS / Windows 系统权限（屏幕录制 / 摄像头 / 麦克风 / 辅助功能）。
  2. 提供最小 REST API（默认 127.0.0.1:8000），让 Web 工作台作为控制台查询、
     启停后台采集与一键打开系统「隐私与安全性」设置。
  3. 后端同学集成时，只需把此模块 import 进 FastAPI/Flask，或在下方
     `on_capture_toggle()` 中接入 mss / opencv / sounddevice 后台线程即可。

用法：
  python3 desktop/os_permissions.py --check    # 打印当前 OS 权限 JSON
  python3 desktop/os_permissions.py --request  # 依次触发缺失的系统授权弹窗
  python3 desktop/os_permissions.py --serve    # 启动轻量 HTTP 控制服务（对接 web/）
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.util
import json
import os
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Dict, Literal

Channel = Literal["screen", "camera", "mic", "accessibility"]
PermStatus = Literal["granted", "denied", "not_determined", "unknown"]

HOST = "127.0.0.1"
PORT = 8000

# 后台采集开关状态（后端同学可在 on_capture_toggle 中对接真实线程）
CAPTURE_STATE: Dict[Channel, bool] = {
    "screen": False,
    "camera": False,
    "mic": False,
    "accessibility": False,
}

MAC_SETTINGS_URLS: Dict[Channel, str] = {
    "screen": "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",
    "camera": "x-apple.systempreferences:com.apple.preference.security?Privacy_Camera",
    "mic": "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone",
    "accessibility": "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
}

WIN_SETTINGS_URLS: Dict[Channel, str] = {
    "screen": "ms-settings:privacy",
    "camera": "ms-settings:privacy-webcam",
    "mic": "ms-settings:privacy-microphone",
    "accessibility": "ms-settings:easeofaccess",
}


# ==================== macOS 原生 TCC 检测（零第三方依赖） ====================

def _macos_check_screen() -> PermStatus:
    try:
        cg_path = ctypes.util.find_library("CoreGraphics")
        if not cg_path:
            return "unknown"
        cg = ctypes.cdll.LoadLibrary(cg_path)
        cg.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
        return "granted" if cg.CGPreflightScreenCaptureAccess() else "denied"
    except Exception:
        return "unknown"


def _macos_request_screen() -> bool:
    try:
        cg_path = ctypes.util.find_library("CoreGraphics")
        if not cg_path:
            return False
        cg = ctypes.cdll.LoadLibrary(cg_path)
        cg.CGRequestScreenCaptureAccess.restype = ctypes.c_bool
        return bool(cg.CGRequestScreenCaptureAccess())
    except Exception:
        return False


def _macos_check_accessibility() -> PermStatus:
    try:
        app_srv_path = ctypes.util.find_library("ApplicationServices")
        if not app_srv_path:
            return "unknown"
        app_srv = ctypes.cdll.LoadLibrary(app_srv_path)
        app_srv.AXIsProcessTrusted.restype = ctypes.c_bool
        return "granted" if app_srv.AXIsProcessTrusted() else "denied"
    except Exception:
        return "unknown"


def _macos_request_accessibility() -> PermStatus:
    """调用 AXIsProcessTrustedWithOptions(prompt=true) 触发辅助功能提示并自动注册宿主进程。"""
    swift_code = (
        "import ApplicationServices\n"
        "let opts = [kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary\n"
        "let trusted = AXIsProcessTrustedWithOptions(opts)\n"
        "print(trusted ? \"granted\" : \"denied\")\n"
    )
    try:
        subprocess.run(
            ["/usr/bin/swift", "-e", swift_code],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except Exception:
        pass
    return _macos_check_accessibility()


def _macos_request_av_media(media_type: str) -> PermStatus:
    """
    实际调用 AVCaptureDevice.requestAccess(for:) 触发 macOS 原生授权弹窗。
    只有真正发起过请求，系统「隐私与安全性 → 摄像头/麦克风」列表中才会出现终端/应用选项。
    """
    swift_media = ".audio" if media_type == "soun" else ".video"
    swift_code = (
        "import AVFoundation\n"
        "import Foundation\n"
        "let sem = DispatchSemaphore(value: 0)\n"
        f"AVCaptureDevice.requestAccess(for: {swift_media}) {{ granted in\n"
        "  print(granted ? \"granted\" : \"denied\")\n"
        "  sem.signal()\n"
        "}\n"
        "_ = sem.wait(timeout: .now() + 20)\n"
    )
    try:
        proc = subprocess.run(
            ["/usr/bin/swift", "-e", swift_code],
            capture_output=True,
            text=True,
            timeout=25,
        )
        out = (proc.stdout or "").strip()
        if out in ("granted", "denied"):
            return out  # type: ignore[return-value]
    except Exception:
        pass
    return _macos_check_av_media(media_type)


def _macos_check_av_media(media_type: str) -> PermStatus:
    """
    通过 ObjC Runtime 查询 AVAuthorizationStatus（不强制依赖 pyobjc）。
    返回值：0=notDetermined, 1=restricted, 2=denied, 3=authorized
    """
    try:
        ctypes.cdll.LoadLibrary(ctypes.util.find_library("AVFoundation") or "")
        objc = ctypes.cdll.LoadLibrary(ctypes.util.find_library("objc") or "")
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.sel_registerName.restype = ctypes.c_void_p

        msg = objc.objc_msgSend
        msg.restype = ctypes.c_void_p
        msg.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]

        ns_str_cls = objc.objc_getClass(b"NSString")
        sel_utf8 = objc.sel_registerName(b"stringWithUTF8String:")
        msg_str = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p)(
            ("objc_msgSend", objc)
        )
        ns_media = msg_str(ns_str_cls, sel_utf8, media_type.encode("utf-8"))

        av_cls = objc.objc_getClass(b"AVCaptureDevice")
        sel_status = objc.sel_registerName(b"authorizationStatusForMediaType:")
        msg_status = ctypes.CFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(
            ("objc_msgSend", objc)
        )
        code = msg_status(av_cls, sel_status, ns_media)
        return {
            0: "not_determined",
            1: "denied",
            2: "denied",
            3: "granted",
        }.get(code, "unknown")
    except Exception:
        return "unknown"


# ==================== 对外统一接口（供后端集成） ====================

def check_all_permissions() -> dict:
    """查询当前系统全部核心权限状态及采集开关状态。"""
    if sys.platform == "darwin":
        statuses: Dict[Channel, PermStatus] = {
            "screen": _macos_check_screen(),
            "camera": _macos_check_av_media("vide"),
            "mic": _macos_check_av_media("soun"),
            "accessibility": _macos_check_accessibility(),
        }
    else:
        # Windows / Linux 默认由各自运行时或首次调用触发系统提示
        statuses = {
            "screen": "granted",
            "camera": "not_determined",
            "mic": "not_determined",
            "accessibility": "granted",
        }

    return {
        "ok": True,
        "platform": sys.platform,
        "permissions": {
            ch: {
                "channel": ch,
                "status": statuses[ch],
                "enabled": CAPTURE_STATE[ch],
                "active": CAPTURE_STATE[ch] and statuses[ch] == "granted",
            }
            for ch in ("screen", "camera", "mic", "accessibility")
        },
    }


def open_system_settings(channel: Channel) -> bool:
    """打开系统「隐私与安全性」对应授权页。"""
    try:
        if sys.platform == "darwin":
            url = MAC_SETTINGS_URLS.get(channel, MAC_SETTINGS_URLS["screen"])
            subprocess.Popen(["open", url])
            return True
        if sys.platform.startswith("win"):
            url = WIN_SETTINGS_URLS.get(channel, "ms-settings:privacy")
            os.startfile(url)  # type: ignore[attr-defined]
            return True
    except Exception:
        pass
    return False


def request_permission(channel: Channel) -> PermStatus:
    """尝试触发系统授权弹窗；若系统拒绝或不支持直弹，则引导打开系统设置。"""
    if sys.platform == "darwin":
        if channel == "screen":
            granted = _macos_request_screen()
            if not granted:
                open_system_settings("screen")
            return _macos_check_screen()
        if channel == "accessibility":
            status = _macos_check_accessibility()
            if status != "granted":
                status = _macos_request_accessibility()
                if status != "granted":
                    open_system_settings("accessibility")
            return _macos_check_accessibility()
        if channel == "camera":
            status = _macos_check_av_media("vide")
            if status == "not_determined":
                status = _macos_request_av_media("vide")
            if status != "granted":
                open_system_settings("camera")
            return _macos_check_av_media("vide")
        if channel == "mic":
            status = _macos_check_av_media("soun")
            if status == "not_determined":
                status = _macos_request_av_media("soun")
            if status != "granted":
                open_system_settings("mic")
            return _macos_check_av_media("soun")

    return check_all_permissions()["permissions"][channel]["status"]


def on_capture_toggle(channel: Channel, enabled: bool) -> None:
    """
    TODO（后端同学接入点）：
      - enabled=True 时启动对应 1s/帧 或实时采集线程：
          screen : mss.mss().grab(...) -> JPEG -> 推理/事件总线
          camera : cv2.VideoCapture(0).read() -> JPEG -> 推理/事件总线
          mic    : sounddevice.InputStream(samplerate=16000, channels=1) -> VAD/ASR
      - enabled=False 时安全停止对应线程并释放设备句柄
    """
    print(f"[Deskstaff OS] capture channel={channel} enabled={enabled}")


def set_channel_enabled(channel: Channel, enabled: bool) -> dict:
    """切换采集开关；开启且未授权时先尝试触发系统授权。"""
    if enabled:
        status = check_all_permissions()["permissions"][channel]["status"]
        if status != "granted":
            request_permission(channel)
    CAPTURE_STATE[channel] = enabled
    on_capture_toggle(channel, enabled)
    return check_all_permissions()


# ==================== 最小 HTTP 桥接服务（供 Web 工作台控制） ====================

class PermissionBridgeHandler(BaseHTTPRequestHandler):
    def _send_json(self, payload: dict, status: int = 200):
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PATCH, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()
        self.wfile.write(raw)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def do_OPTIONS(self):
        self._send_json({"ok": True}, status=204)

    def do_GET(self):
        if self.path == "/api/permissions":
            self._send_json(check_all_permissions())
            return
        if self.path == "/api/health":
            self._send_json({
                "ok": True,
                "mode": "live",
                "model": "MiniCPM-o 12B",
                "engine": "os_permissions_bridge",
                "vramUsedGb": 0,
                "vramTotalGb": 16,
                "ttftMs": 0,
                "e2eMs": 0,
                "petConnected": False,
            })
            return
        self._send_json({"ok": False, "error": "Not found"}, status=404)

    def do_POST(self):
        if self.path == "/api/permissions/open-settings":
            body = self._read_json()
            ch = body.get("channel", "screen")
            if ch not in CAPTURE_STATE:
                self._send_json({"ok": False, "error": "Invalid channel"}, status=400)
                return
            ok = open_system_settings(ch)
            self._send_json({"ok": ok, "channel": ch})
            return

        if self.path.startswith("/api/permissions/"):
            ch = self.path.split("/api/permissions/", 1)[1].strip("/")
            if ch not in CAPTURE_STATE:
                self._send_json({"ok": False, "error": "Invalid channel"}, status=400)
                return
            body = self._read_json()
            enabled = bool(body.get("enabled", True))
            self._send_json(set_channel_enabled(ch, enabled))  # type: ignore[arg-type]
            return

        self._send_json({"ok": False, "error": "Not found"}, status=404)

    def log_message(self, fmt: str, *args):
        sys.stdout.write(f"[OSPerm] {fmt % args}\n")


def main():
    parser = argparse.ArgumentParser(description="Deskstaff OS 权限检测与本地桥接脚本")
    parser.add_argument("--check", action="store_true", help="输出当前系统权限 JSON")
    parser.add_argument("--request", action="store_true", help="依次触发缺失的系统授权")
    parser.add_argument("--serve", action="store_true", help="启动 HTTP 桥接服务（默认 127.0.0.1:8000）")
    parser.add_argument("--port", type=int, default=PORT)
    args = parser.parse_args()

    if args.check:
        print(json.dumps(check_all_permissions(), ensure_ascii=False, indent=2))
        return

    if args.request:
        for ch in ("screen", "camera", "mic", "accessibility"):
            status = request_permission(ch)  # type: ignore[arg-type]
            print(f"{ch}: {status}")
        return

    # 默认或 --serve 启动桥接服务
    server = ThreadingHTTPServer((HOST, args.port), PermissionBridgeHandler)
    print(f"Deskstaff OS 权限桥接服务已启动：http://{HOST}:{args.port}")
    print("接口：GET /api/permissions | POST /api/permissions/<channel> | POST /api/permissions/open-settings")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
        server.server_close()


if __name__ == "__main__":
    main()
