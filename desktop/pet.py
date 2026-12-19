#!/usr/bin/env python3
"""
Deskstaff OS-Level Floating PetWindow (PySide6)
------------------------------------------------
Adorable animated cartoon stick-figure sitting at a laptop desk,
truly floating on top of all desktop apps (including macOS fullscreen apps).

Features:
- 7 expressive animated states:
    idle / listening / thinking / speaking / working / alert / sleep
- Hover eye-tracking & happy reaction
- Cute dangling pose while dragging + 12px edge snap
- Click to wake / interrupt / poke-wave & open Dashboard
- Double-click to enter listening mode
- Right-click context menu (including instant preview of all 7 states!)
- Subscribes to backend ws://127.0.0.1:8000/ws (same stream as React Dashboard)

Install:
    pip install PySide6 websockets
Run:
    python3 desktop/pet.py
"""

import asyncio
import json
import math
import random
import sys
import threading
import webbrowser

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, Signal, QObject
from PySide6.QtGui import (
    QAction,
    QBrush,
    QColor,
    QFont,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import QApplication, QLabel, QMenu, QVBoxLayout, QWidget

DASHBOARD_URL = "http://127.0.0.1:5173/?open=dashboard"
WS_URL = "ws://127.0.0.1:8000/ws"

STATE_COLORS = {
    "idle": QColor("#22E0D0"),
    "listening": QColor("#6C5CE7"),
    "thinking": QColor("#8B7BFF"),
    "speaking": QColor("#6C5CE7"),
    "working": QColor("#22E0D0"),
    "alert": QColor("#FF6B6B"),
    "sleep": QColor("#8B93B0"),
}

STATE_LABELS = {
    "idle": "待机",
    "listening": "倾听中",
    "thinking": "思考中",
    "speaking": "说话中",
    "working": "敲代码中",
    "alert": "提醒中",
    "sleep": "趴桌休眠",
}


class WsBridge(QObject):
    event_received = Signal(dict)


def run_ws_listener(bridge: WsBridge):
    try:
        import websockets
    except ImportError:
        return

    async def loop():
        attempt = 0
        while True:
            try:
                async with websockets.connect(WS_URL) as ws:
                    attempt = 0
                    async for raw in ws:
                        try:
                            data = json.loads(raw)
                            bridge.event_received.emit(data)
                        except Exception:
                            pass
            except Exception:
                delay = min(0.2 * (2 ** attempt), 3.2)
                attempt = min(attempt + 1, 5)
                await asyncio.sleep(delay)

    asyncio.run(loop())


class StickmanDeskWidget(QWidget):
    """Crisp anti-aliased cartoon stick-figure sitting at a laptop desk."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(164, 148)
        self.pet_state = "idle"
        self.hovered = False
        self.dragging = False
        self.poke_timer = 0.0
        self.t = 0.0
        self.blink_countdown = 2.8
        self.blinking = False

        self.anim_timer = QTimer(self)
        self.anim_timer.timeout.connect(self._tick)
        self.anim_timer.start(42)  # ~24 fps smooth

    def set_state(self, state: str):
        self.pet_state = state if state in STATE_COLORS else "idle"
        # Save CPU during sleep (~6 fps) while keeping zZz drifting gently
        if self.pet_state == "sleep":
            self.anim_timer.setInterval(140)
        elif self.pet_state == "idle":
            self.anim_timer.setInterval(60)
        else:
            self.anim_timer.setInterval(40)
        self.update()

    def trigger_poke(self):
        self.poke_timer = 0.55
        self.update()

    def _tick(self):
        dt = self.anim_timer.interval() / 1000.0
        self.t += dt
        if self.poke_timer > 0:
            self.poke_timer = max(0.0, self.poke_timer - dt)

        self.blink_countdown -= dt
        if self.blink_countdown <= 0:
            if not self.blinking:
                self.blinking = True
                self.blink_countdown = 0.13
            else:
                self.blinking = False
                self.blink_countdown = random.uniform(2.6, 4.8)

        self.update()

    def _stroke_pen(self, color: QColor, width: float = 3.2) -> QPen:
        pen = QPen(color)
        pen.setWidthF(width)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        return pen

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        t = self.t
        st = self.pet_state
        accent = STATE_COLORS[st]

        # Subtle floating backdrop badge so figure pops cleanly on light AND dark wallpapers
        # (Ultra sleek translucent obsidian pad beneath the desk only)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(11, 14, 20, 128 if st != "sleep" else 88))
        p.drawRoundedRect(QRectF(14, 42, 136, 98), 22, 22)

        p.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), 110 if st != "sleep" else 55), 1.4))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(QRectF(14, 42, 136, 98), 22, 22)

        # Ground shadow line under chair & desk
        ink = QColor("#F2F4FA")
        ink_soft = QColor("#B9C2D8")
        outline_dark = QColor("#0B0E14")

        # Poke hop offset
        hop = -math.sin((self.poke_timer / 0.55) * math.pi) * 9.0 if self.poke_timer > 0 else 0.0
        breath = math.sin(t * (4.6 if st == "alert" else 2.2)) * (1.8 if st == "alert" else 1.2)
        if st == "sleep":
            breath = math.sin(t * 1.1) * 0.6

        # Drag tilt
        p.save()
        if self.dragging:
            p.translate(82, 92)
            p.rotate(math.sin(t * 8.0) * 5.0 - 4.0)
            p.translate(-82, -92)

        # Desk & chair coordinates
        desk_y = 104.0
        p.setPen(self._stroke_pen(QColor("#3E4760"), 2.4))
        p.drawLine(QPointF(26, 128), QPointF(138, 128))  # floor line

        # Minimalist desk (right side)
        p.setPen(self._stroke_pen(ink_soft, 3.0))
        p.drawLine(QPointF(76, desk_y), QPointF(132, desk_y))  # tabletop
        p.drawLine(QPointF(126, desk_y), QPointF(126, 128))    # right leg
        p.drawLine(QPointF(82, desk_y), QPointF(82, 128))      # inner leg

        # Tiny coffee mug on far right of desk
        mug_x = 117.0
        p.setPen(self._stroke_pen(ink_soft, 1.8))
        p.setBrush(QColor("#1B2130"))
        p.drawRoundedRect(QRectF(mug_x, desk_y - 10, 9, 10), 2, 2)
        # Cup handle
        p.setBrush(Qt.NoBrush)
        p.drawArc(QRectF(mug_x + 7.5, desk_y - 8, 4.5, 5.5), -90 * 16, 180 * 16)
        # Rising coffee steam (when awake)
        if st != "sleep":
            steam_pen = QPen(QColor(255, 255, 255, 95), 1.3, Qt.SolidLine, Qt.RoundCap)
            p.setPen(steam_pen)
            for k in range(2):
                sy = (t * 14 + k * 7) % 14
                sw = math.sin(t * 3.0 + k * 2.1) * 2.2
                p.drawLine(
                    QPointF(mug_x + 3 + k * 3 + sw * 0.5, desk_y - 12 - sy * 0.6),
                    QPointF(mug_x + 3 + k * 3 - sw * 0.5, desk_y - 16 - sy * 0.6),
                )

        # Laptop on desk
        lap_base_x = 84.0
        p.setPen(self._stroke_pen(ink, 2.5))
        p.drawLine(QPointF(lap_base_x, desk_y - 1.5), QPointF(lap_base_x + 24, desk_y - 1.5))  # base
        # Tilted screen back facing stickman
        screen_tilt = 111.0 if st != "sleep" else 107.0
        screen_top_y = desk_y - 20.0 if st != "sleep" else desk_y - 13.0
        p.setBrush(QColor("#171B28"))
        p.drawLine(QPointF(lap_base_x + 22, desk_y - 1.5), QPointF(screen_tilt, screen_top_y))

        # Soft laptop screen glow hitting the stickman
        if st != "sleep":
            glow_alpha = 70 + int(30 * math.sin(t * (7.0 if st == "working" else 3.2)))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(accent.red(), accent.green(), accent.blue(), glow_alpha))
            glow_poly = QPainterPath()
            glow_poly.moveTo(lap_base_x + 21, desk_y - 2)
            glow_poly.lineTo(screen_tilt - 1, screen_top_y + 1)
            glow_poly.lineTo(lap_base_x - 10, screen_top_y - 6)
            glow_poly.lineTo(lap_base_x - 6, desk_y - 2)
            glow_poly.closeSubpath()
            p.drawPath(glow_poly)

            # Tiny active screen line
            p.setPen(self._stroke_pen(accent, 2.0))
            p.drawLine(QPointF(lap_base_x + 20, desk_y - 5), QPointF(screen_tilt - 2, screen_top_y + 3))

        # Minimalist office chair (left side)
        chair_x = 46.0
        p.setPen(self._stroke_pen(QColor("#5E6884"), 2.6))
        p.drawLine(QPointF(chair_x - 10, 108), QPointF(chair_x + 12, 108))   # seat
        p.drawLine(QPointF(chair_x - 10, 108), QPointF(chair_x - 13, 84))    # backrest
        p.drawLine(QPointF(chair_x + 1, 108), QPointF(chair_x + 1, 128))     # stem
        p.drawLine(QPointF(chair_x - 8, 128), QPointF(chair_x + 10, 128))    # wheel bar

        # ================= Stick-Figure Body =================
        lean_x = 0.0
        head_drop_y = 0.0
        if st == "listening":
            lean_x = 7.0
            head_drop_y = 2.0
        elif st == "working":
            lean_x = 6.0
            head_drop_y = 4.0
        elif st == "thinking":
            lean_x = -3.0
            head_drop_y = -1.0
        elif st == "sleep":
            lean_x = 24.0
            head_drop_y = 24.0

        hip = QPointF(50.0, 104.0 + hop * 0.4)
        shoulder = QPointF(52.0 + lean_x * 0.55, 81.0 + breath + hop + (head_drop_y * 0.5))
        head_center = QPointF(56.0 + lean_x, 62.0 + breath + hop + head_drop_y)

        # Legs (sitting bent at knee, kicking slightly when happy/dragging)
        leg_kick = math.sin(t * 9.0) * 4.0 if self.dragging else 0.0
        knee = QPointF(68.0, 106.0 + hop * 0.3)
        foot = QPointF(71.0 + leg_kick, 126.0)
        knee2 = QPointF(64.0, 107.0 + hop * 0.3)
        foot2 = QPointF(66.0 - leg_kick, 126.0)

        p.setPen(self._stroke_pen(ink_soft, 3.3))
        p.drawLine(hip, knee2)
        p.drawLine(knee2, foot2)
        p.setPen(self._stroke_pen(ink, 3.5))
        p.drawLine(hip, knee)
        p.drawLine(knee, foot)

        # Torso spine
        p.setPen(self._stroke_pen(ink, 3.8))
        p.drawLine(hip, shoulder)

        # Tiny neat tie/badge accent on chest
        p.setPen(self._stroke_pen(accent, 2.2))
        p.drawLine(
            QPointF(shoulder.x() + 1, shoulder.y() + 5),
            QPointF((shoulder.x() + hip.x()) * 0.5 + 1, (shoulder.y() + hip.y()) * 0.5 + 2),
        )

        # Arms based on state!
        if st == "sleep":
            # Arms folded flat on desk as pillow
            p.setPen(self._stroke_pen(ink, 3.2))
            p.drawLine(shoulder, QPointF(79, desk_y - 3))
            p.drawLine(QPointF(79, desk_y - 3), QPointF(92, desk_y - 3))
        elif st == "working":
            # Rapid typing alternation on laptop keyboard
            tap1 = abs(math.sin(t * 16.0)) * 4.5
            tap2 = abs(math.sin(t * 16.0 + math.pi * 0.7)) * 4.5
            p.setPen(self._stroke_pen(ink_soft, 3.0))
            p.drawLine(shoulder, QPointF(72, 96))
            p.drawLine(QPointF(72, 96), QPointF(89, desk_y - 3 - tap1))
            p.setPen(self._stroke_pen(ink, 3.3))
            p.drawLine(shoulder, QPointF(76, 94))
            p.drawLine(QPointF(76, 94), QPointF(94, desk_y - 3 - tap2))
        elif st == "thinking":
            # Left arm resting, right hand tapping chin!
            p.setPen(self._stroke_pen(ink_soft, 3.0))
            p.drawLine(shoulder, QPointF(72, 98))
            p.drawLine(QPointF(72, 98), QPointF(85, desk_y - 2))
            p.setPen(self._stroke_pen(ink, 3.3))
            elbow = QPointF(68, 86 + math.sin(t * 3.0) * 1.2)
            chin = QPointF(head_center.x() + 5, head_center.y() + 10)
            p.drawLine(shoulder, elbow)
            p.drawLine(elbow, chin)
        elif st == "alert" or self.poke_timer > 0:
            # Cute wave / raised arm!
            wave = math.sin(t * 14.0) * 8.0
            p.setPen(self._stroke_pen(ink_soft, 3.0))
            p.drawLine(shoulder, QPointF(72, 98))
            p.drawLine(QPointF(72, 98), QPointF(86, desk_y - 2))
            p.setPen(self._stroke_pen(ink, 3.3))
            elbow = QPointF(38, 72 + hop)
            hand = QPointF(31 + wave, 52 + hop)
            p.drawLine(shoulder, elbow)
            p.drawLine(elbow, hand)
        elif st == "speaking":
            # Friendly gesturing hand while speaking
            gest = math.sin(t * 6.5) * 4.5
            p.setPen(self._stroke_pen(ink_soft, 3.0))
            p.drawLine(shoulder, QPointF(72, 98))
            p.drawLine(QPointF(72, 98), QPointF(86, desk_y - 2))
            p.setPen(self._stroke_pen(ink, 3.3))
            elbow = QPointF(70, 88 + gest * 0.4)
            hand = QPointF(78 + gest * 0.6, 75 + gest)
            p.drawLine(shoulder, elbow)
            p.drawLine(elbow, hand)
        else:
            # Relaxed idle / listening hands near keyboard
            tap = abs(math.sin(t * 5.0)) * 2.0 if st == "idle" else 0.0
            p.setPen(self._stroke_pen(ink_soft, 3.0))
            p.drawLine(shoulder, QPointF(72, 97))
            p.drawLine(QPointF(72, 97), QPointF(87, desk_y - 2))
            p.setPen(self._stroke_pen(ink, 3.3))
            p.drawLine(shoulder, QPointF(75, 96))
            p.drawLine(QPointF(75, 96), QPointF(92, desk_y - 2 - tap))

        # ================= Expressive Head =================
        hr = 14.5
        p.setPen(self._stroke_pen(ink, 3.2))
        p.setBrush(QColor("#141925"))
        p.drawEllipse(head_center, hr, hr)

        # Tiny cute hair tuft on top of head
        p.setPen(self._stroke_pen(ink, 2.6))
        p.drawArc(
            QRectF(head_center.x() - 6, head_center.y() - hr - 5, 11, 9),
            10 * 16,
            125 * 16,
        )

        # Minimalist glowing headset arc (subtle high-tech secretary charm)
        p.setPen(self._stroke_pen(accent, 2.2))
        p.drawArc(
            QRectF(head_center.x() - hr - 1.5, head_center.y() - hr - 1.5, hr * 2 + 3, hr * 2 + 3),
            95 * 16,
            90 * 16,
        )
        p.setBrush(accent)
        p.setPen(Qt.NoPen)
        p.drawEllipse(QPointF(head_center.x() - hr - 1, head_center.y() + 1), 3.0, 4.2)

        # Eyes & mouth (facing slightly right toward laptop, or peeking at user when hovered/listening!)
        eye_shift_x = 1.5 if st == "thinking" else (3.0 if st in ("working", "idle") else 0.5)
        if self.hovered and st == "idle":
            eye_shift_x = -0.5
        eye_shift_y = -2.5 if st == "thinking" else 0.0
        ex1 = head_center.x() - 4.0 + eye_shift_x
        ex2 = head_center.x() + 5.0 + eye_shift_x
        ey = head_center.y() - 1.0 + eye_shift_y

        p.setPen(self._stroke_pen(ink, 2.2))
        if st == "sleep" or self.blinking:
            # Cute closed sleepy/blink arcs
            p.drawLine(QPointF(ex1 - 2.5, ey + 1), QPointF(ex1 + 2.5, ey + 1))
            p.drawLine(QPointF(ex2 - 2.5, ey + 1), QPointF(ex2 + 2.5, ey + 1))
        elif st == "alert":
            p.setBrush(ink)
            p.setPen(Qt.NoPen)
            p.drawEllipse(QPointF(ex1, ey), 2.5, 2.5)
            p.drawEllipse(QPointF(ex2, ey), 2.5, 2.5)
            # Surprised 'o' mouth
            p.setPen(self._stroke_pen(accent, 1.9))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(head_center.x() + 1 + eye_shift_x, head_center.y() + 7), 2.6, 2.8)
        else:
            # Friendly bright eyes
            p.setBrush(ink)
            p.setPen(Qt.NoPen)
            p.drawEllipse(QPointF(ex1, ey), 2.1, 2.3)
            p.drawEllipse(QPointF(ex2, ey), 2.1, 2.3)

            # Mouth
            p.setPen(self._stroke_pen(ink_soft, 1.8))
            p.setBrush(Qt.NoBrush)
            if st == "speaking":
                open_h = 2.0 + abs(math.sin(t * 14.0)) * 3.8
                p.setBrush(accent)
                p.setPen(Qt.NoPen)
                p.drawEllipse(QPointF(head_center.x() + 1.5, head_center.y() + 7.2), 3.4, open_h)
            elif self.hovered or self.poke_timer > 0 or st == "listening":
                p.drawArc(
                    QRectF(head_center.x() - 3 + eye_shift_x, head_center.y() + 3, 9, 6),
                    200 * 16,
                    140 * 16,
                )
            elif st == "thinking":
                p.drawLine(
                    QPointF(head_center.x() - 2, head_center.y() + 7),
                    QPointF(head_center.x() + 4, head_center.y() + 6),
                )
            else:
                p.drawArc(
                    QRectF(head_center.x() - 2 + eye_shift_x, head_center.y() + 4, 7, 4),
                    205 * 16,
                    130 * 16,
                )

        # ================= Floating State Badges Above Head =================
        if st == "thinking":
            for i in range(3):
                by = math.sin(t * 5.0 - i * 0.7) * 3.0
                p.setBrush(accent)
                p.setPen(Qt.NoPen)
                p.drawEllipse(QPointF(head_center.x() + 16 + i * 9, head_center.y() - 18 + by), 2.8, 2.8)
        elif st == "listening":
            # Pulsing soundwave bars beside headset
            p.setPen(self._stroke_pen(accent, 2.6))
            for i in range(3):
                h = 5 + abs(math.sin(t * 8.0 + i * 0.9)) * 10
                bx = head_center.x() - 26 - i * 6
                p.drawLine(QPointF(bx, head_center.y() - h / 2), QPointF(bx, head_center.y() + h / 2))
        elif st == "alert":
            pulse = math.sin(t * 10.0) * 2.0
            p.setBrush(accent)
            p.setPen(QPen(outline_dark, 1.5))
            p.drawEllipse(QPointF(head_center.x() + 18, head_center.y() - 18 + pulse), 9.5, 9.5)
            p.setPen(self._stroke_pen(QColor("#FFFFFF"), 2.4))
            p.drawLine(QPointF(head_center.x() + 18, head_center.y() - 23 + pulse), QPointF(head_center.x() + 18, head_center.y() - 17 + pulse))
            p.setBrush(QColor("#FFFFFF"))
            p.setPen(Qt.NoPen)
            p.drawEllipse(QPointF(head_center.x() + 18, head_center.y() - 13.5 + pulse), 1.4, 1.4)
        elif st == "sleep":
            p.setFont(QFont("Inter", 11, QFont.Bold))
            for i, ch in enumerate(("z", "Z", "z")):
                prog = (t * 0.6 + i * 0.33) % 1.0
                zx = head_center.x() + 6 + prog * 18 + math.sin(prog * 6) * 3
                zy = head_center.y() - 14 - prog * 24
                alpha = int((1.0 - prog) * 200)
                p.setPen(QColor(185, 194, 216, alpha))
                p.drawText(QPointF(zx, zy), ch)
        elif st == "working":
            # Tiny rising sparkle dots above laptop
            for i in range(2):
                prog = (t * 1.4 + i * 0.5) % 1.0
                sx = 102 + i * 10
                sy = 78 - prog * 18
                p.setBrush(QColor(accent.red(), accent.green(), accent.blue(), int((1 - prog) * 200)))
                p.setPen(Qt.NoPen)
                p.drawEllipse(QPointF(sx, sy), 2.2, 2.2)

        p.restore()


class PetWindow(QWidget):
    def __init__(self):
        super().__init__()
        self._dragging = False
        self._moved = False
        self._drag_offset = QPoint()

        flags = Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        if sys.platform == "darwin":
            self.setAttribute(Qt.WA_MacAlwaysShowToolWindow, True)

        self.resize(260, 224)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.setAlignment(Qt.AlignRight | Qt.AlignBottom)

        self.bubble = QLabel("")
        self.bubble.setWordWrap(True)
        self.bubble.setMaximumWidth(250)
        self.bubble.setFont(QFont("PingFang SC", 12))
        self.bubble.setStyleSheet(
            """
            QLabel {
                background-color: rgba(18, 21, 31, 242);
                color: #E6E9F2;
                border: 1px solid rgba(255, 255, 255, 0.14);
                border-radius: 14px;
                padding: 8px 12px;
            }
            """
        )
        self.bubble.hide()
        layout.addWidget(self.bubble, 0, Qt.AlignRight)

        self.stickman = StickmanDeskWidget(self)
        layout.addWidget(self.stickman, 0, Qt.AlignRight)

        self.bubble_timer = QTimer(self)
        self.bubble_timer.setSingleShot(True)
        self.bubble_timer.timeout.connect(self.bubble.hide)

        self._place_default_corner()

        # Connect WS event bus
        self.bridge = WsBridge()
        self.bridge.event_received.connect(self._handle_ws_event)
        threading.Thread(target=run_ws_listener, args=(self.bridge,), daemon=True).start()

    def _place_default_corner(self):
        screen = QApplication.primaryScreen().availableGeometry()
        self.move(screen.right() - self.width() - 20, screen.bottom() - self.height() - 18)

    def set_pet_state(self, state: str):
        self.stickman.set_state(state)

    def show_bubble(self, text: str, alert: bool = False):
        self.bubble.setText(text[:80])
        self.bubble.show()
        self.bubble_timer.stop()
        if not alert:
            self.bubble_timer.start(max(2500, int(len(text) * 120)))

    def _handle_ws_event(self, evt: dict):
        etype = evt.get("type")
        if etype == "state" and evt.get("pet"):
            self.set_pet_state(evt["pet"])
        elif etype == "asr.partial" and evt.get("text"):
            self.set_pet_state("listening")
            self.show_bubble(evt["text"], alert=True)
        elif etype == "proactive.suggest" and evt.get("text"):
            self.set_pet_state("speaking")
            self.show_bubble(evt["text"])
        elif etype == "task.update" and evt.get("step"):
            self.set_pet_state("working")
            self.show_bubble(f"执行中：{evt['step']}")
        elif etype == "privacy.request":
            self.set_pet_state("alert")
            self.show_bubble(f"出网待确认：{evt.get('task', '')}", alert=True)

    def enterEvent(self, event):
        self.stickman.hovered = True
        self.stickman.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.stickman.hovered = False
        self.stickman.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._dragging = True
            self._moved = False
            self.stickman.dragging = False
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event):
        if self._dragging:
            pos = event.globalPosition().toPoint() - self._drag_offset
            if (pos - self.frameGeometry().topLeft()).manhattanLength() > 3:
                self._moved = True
                self.stickman.dragging = True
            self.move(pos)
            event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._dragging = False
            self.stickman.dragging = False
            if self._moved:
                screen = QApplication.primaryScreen().availableGeometry()
                geo = self.frameGeometry()
                x, y = geo.x(), geo.y()
                if abs(x - screen.left()) <= 12:
                    x = screen.left() + 8
                elif abs(screen.right() - geo.right()) <= 12:
                    x = screen.right() - geo.width() - 8
                self.move(x, y)
            else:
                st = self.stickman.pet_state
                if st in ("speaking", "thinking"):
                    self.set_pet_state("listening")
                    self.bubble.hide()
                elif st == "sleep":
                    self.set_pet_state("idle")
                    self.stickman.trigger_poke()
                else:
                    self.stickman.trigger_poke()
                    webbrowser.open(DASHBOARD_URL)
            event.accept()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.set_pet_state("listening")
            self.show_bubble("我在听，请说。")
            event.accept()

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        act_open = QAction("打开工作台", self)
        act_open.triggered.connect(lambda: webbrowser.open(DASHBOARD_URL))
        menu.addAction(act_open)
        menu.addSeparator()

        state_menu = menu.addMenu("预览动作状态")
        for key, label in STATE_LABELS.items():
            act = QAction(label, self)
            act.triggered.connect(lambda _checked=False, s=key: self.set_pet_state(s))
            state_menu.addAction(act)

        menu.addSeparator()
        act_quit = QAction("退出挂件", self)
        act_quit.triggered.connect(QApplication.quit)
        menu.addAction(act_quit)
        menu.exec(event.globalPos())


if __name__ == "__main__":
    app = QApplication(sys.argv)
    win = PetWindow()
    win.show()
    sys.exit(app.exec())
