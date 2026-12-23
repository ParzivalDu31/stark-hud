#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
J.A.R.V.I.S. - Mark LXXXV  |  Controle gestuel + HUD holographique pour macOS
Touches :  M = Mini-HUD / Plein HUD   C = changer de camera   Q = quitter
"""
import os
import sys
import math
import time
import subprocess
import unicodedata
import json
import threading
from collections import deque, Counter

import cv2
import numpy as np
import psutil
import pyautogui
import Quartz
import mediapipe as mp
from mediapipe.tasks import python as mp_tasks
from mediapipe.tasks.python import vision

pyautogui.PAUSE = 0
pyautogui.MINIMUM_DURATION = 0
pyautogui.FAILSAFE = True  # coin haut-gauche = arret d'urgence (le curseur reste a 5 px des bords)

HERE = os.path.dirname(os.path.abspath(__file__))


def _find_model():
    """Modele MediaPipe : variable STARK_HUD_MODEL, sinon a cote du script (telecharge par setup.sh)."""
    for p in (os.environ.get("STARK_HUD_MODEL"), os.path.join(HERE, "hand_landmarker.task"),
              os.path.expanduser("~/stark_hud_env/hand_landmarker.task")):
        if p and os.path.exists(p):
            return p
    return os.path.join(HERE, "hand_landmarker.task")


MODEL_PATH = _find_model()
WIN = "J.A.R.V.I.S. MK LXXXV"
W, H = 640, 360                      # resolution interne (traitement + HUD)
SCREEN_W, SCREEN_H = pyautogui.size()
MINI_SIZE = (320, 180)
_fw = min(1280, int(SCREEN_W * 0.85))
FULL_SIZE = (_fw, _fw * 9 // 16)

CYAN = (255, 240, 40)                # BGR
CYAN_DIM = (150, 110, 10)
ORANGE = (0, 140, 255)
RED = (70, 70, 255)
WHITE = (255, 255, 225)
FONT = cv2.FONT_HERSHEY_SIMPLEX
DEVNULL = subprocess.DEVNULL
cv2.setNumThreads(1)          # evite l'attente active du pool de fils d'OpenCV (images de 640x360 : inutile de paralleliser)


def ascii_txt(s):
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")


# ----------------------------------------------------------------- voix & sons
def say(text):
    try:
        subprocess.Popen(["say", "-v", "Thomas", text], stdout=DEVNULL, stderr=DEVNULL)
    except Exception:
        pass


def sound(name):
    path = "/System/Library/Sounds/%s.aiff" % name
    if os.path.exists(path):
        try:
            subprocess.Popen(["afplay", path], stdout=DEVNULL, stderr=DEVNULL)
        except Exception:
            pass


# --------------------------------------------------------------------- cameras
def request_camera_access():
    """Declenche la demande de permission Camera et renvoie le statut (3 = autorise)."""
    try:
        import AVFoundation as AVF
        st = AVF.AVCaptureDevice.authorizationStatusForMediaType_(AVF.AVMediaTypeVideo)
        if st == 0:
            AVF.AVCaptureDevice.requestAccessForMediaType_completionHandler_(
                AVF.AVMediaTypeVideo, lambda granted: None)
            for _ in range(60):
                time.sleep(0.5)
                st = AVF.AVCaptureDevice.authorizationStatusForMediaType_(AVF.AVMediaTypeVideo)
                if st != 0:
                    break
        return int(st)
    except Exception as e:
        print("[CAM] AVFoundation indisponible :", e)
        return -1


def list_cameras():
    """Liste (index_opencv, nom) des cameras video via AVFoundation."""
    try:
        import AVFoundation as AVF
        devs = list(AVF.AVCaptureDevice.devicesWithMediaType_(AVF.AVMediaTypeVideo))
        try:
            devs += list(AVF.AVCaptureDevice.devicesWithMediaType_(AVF.AVMediaTypeMuxed))
        except Exception:
            pass
        return [(i, str(d.localizedName())) for i, d in enumerate(devs)]
    except Exception as e:
        print("[CAM] Liste des cameras impossible :", e)
        return []


EXT_KEYS = ("iphone", "ipad", "continuity", "continuite", "studio display", "external", "usb", "logitech", "webcam")
BUILTIN_KEYS = ("facetime", "macbook", "built-in", "integr")


def is_selectable(name):
    n = name.lower()
    return not any(k in n for k in ("desk view", "virtual", "obs", "snap camera"))


def choose_default(cams):
    sel = [c for c in cams if is_selectable(c[1])]
    for c in sel:
        if any(k in c[1].lower() for k in EXT_KEYS):
            return c
    for c in sel:
        if any(k in c[1].lower() for k in BUILTIN_KEYS):
            return c
    return sel[0] if sel else (0, "Camera 0")


def open_camera(index):
    cap = cv2.VideoCapture(index, cv2.CAP_AVFOUNDATION)
    if not cap.isOpened():
        cap.release()
        return None
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
    for _ in range(30):                      # laisse la camera se stabiliser
        ok, _f = cap.read()
        if ok:
            return cap
        time.sleep(0.1)
    cap.release()
    return None


def open_any(selectable, start):
    n = len(selectable)
    for k in range(n):
        pos = (start + k) % n
        cap = open_camera(selectable[pos][0])
        if cap is not None:
            return cap, pos
    return None, -1


def fit_169(frame):
    h, w = frame.shape[:2]
    target = w * 9 / 16.0
    if abs(h - target) < 2:
        return frame
    if h > target:
        off = int((h - target) / 2)
        return frame[off:off + int(target)]
    nw = int(h * 16 / 9)
    off = (w - nw) // 2
    return frame[:, off:off + nw]


# ---------------------------------------------------------------------- gestes
def dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def dist3(a, b):
    return math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)


PINCH_ON = {"left": 0.33, "double": 0.28, "right": 0.28}   # rapport distance pouce-doigt / taille de la paume
PINCH2_ON = {"left": 0.24, "double": 0.21, "right": 0.21}   # distance IMAGE pouce-doigt / taille de la paume
PINCH_OFF = 0.50                                            # hysteresis : on lache seulement au-dessus


def analyse(lm, lw):
    """lm = 21 points image (px) ; lw = 21 points 'monde' (metres, 3D) -> mesures independantes de la distance
    a la camera et de la perspective."""
    w = lw[0]
    hw = max(dist3(w, lw[9]), 1e-6)
    s2 = max(dist(lm[0], lm[9]), dist(lm[5], lm[17]), 1.0)     # taille de paume dans l'image (robuste a la rotation)
    reach = {"index": dist3(lw[8], w) / hw, "middle": dist3(lw[12], w) / hw,
             "ring": dist3(lw[16], w) / hw, "pinky": dist3(lw[20], w) / hw}

    def ext(tip, pip, key):
        return dist3(lw[tip], w) > dist3(lw[pip], w) * 1.05 and reach[key] > 1.3

    f = {
        "thumb": dist3(lw[4], lw[17]) > dist3(lw[3], lw[17]) * 1.05 and dist3(lw[4], lw[5]) > 0.6 * hw,
        "index": ext(8, 6, "index"), "middle": ext(12, 10, "middle"),
        "ring": ext(16, 14, "ring"), "pinky": ext(20, 18, "pinky"),
    }
    return {
        "f": f, "reach": reach, "hand": max(dist(lm[0], lm[9]), 1.0), "s2": s2,
        "pinch2": {"left": dist(lm[4], lm[8]) / s2, "double": dist(lm[4], lm[12]) / s2, "right": dist(lm[4], lm[16]) / s2},
        "pinch": {"left": dist3(lw[4], lw[8]) / hw, "double": dist3(lw[4], lw[12]) / hw,
                  "right": dist3(lw[4], lw[16]) / hw},
        # un doigt replie dans la paume ne peut pas "pincer" : il doit etre un minimum tendu
        "elig": {"left": reach["index"] > 0.75, "double": reach["middle"] > 1.15, "right": reach["ring"] > 1.15},
        "spread": dist3(lw[8], lw[20]) / hw, "im": dist3(lw[8], lw[12]) / hw,
    }


def classify(a):
    f, r = a["f"], a["reach"]
    n4 = int(f["index"]) + int(f["middle"]) + int(f["ring"]) + int(f["pinky"])
    if r["index"] < 0.85 and max(r["middle"], r["ring"], r["pinky"]) < 1.0:   # index vraiment rentre (sinon c'est un pincement)
        return "fist"
    if n4 == 4 and f["thumb"] and a["spread"] > 1.0:
        return "open"
    if f["index"] and f["middle"] and not f["ring"] and not f["pinky"] and a["im"] < 0.5:
        return "scroll"
    if (f["index"] or r["index"] > 1.45) and not f["middle"] and not f["ring"] and not f["pinky"]:
        return "point"
    return "other"


class OneEuro:
    """Filtre 1-euro : tres stable quand la main est immobile, quasi sans retard quand elle bouge vite."""

    def __init__(self, mincut=1.2, beta=0.012, dcut=1.0):
        self.mincut, self.beta, self.dcut = mincut, beta, dcut
        self.reset()

    def reset(self):
        self.t, self.x, self.dx = None, None, None

    @staticmethod
    def _a(cut, dt):
        return 1.0 / (1.0 + (1.0 / (2.0 * math.pi * cut)) / dt)

    def __call__(self, p, t):
        if self.t is None or t - self.t > 0.5:
            self.t, self.x, self.dx = t, [p[0], p[1]], [0.0, 0.0]
            return p[0], p[1]
        dt = max(t - self.t, 1e-3)
        out = []
        for i in (0, 1):
            self.dx[i] += self._a(self.dcut, dt) * ((p[i] - self.x[i]) / dt - self.dx[i])
            cut = self.mincut + self.beta * abs(self.dx[i])
            self.x[i] += self._a(cut, dt) * (p[i] - self.x[i])
            out.append(self.x[i])
        self.t = t
        return out[0], out[1]


# ---------------------------------------------- souris / clavier natifs macOS (Quartz)
def _mouse(evtype, x, y, button=Quartz.kCGMouseButtonLeft, state=1):
    ev = Quartz.CGEventCreateMouseEvent(None, evtype, (float(x), float(y)), button)
    Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGMouseEventClickState, state)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)


def scroll_px(dy):
    ev = Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitPixel, 1, int(dy))
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)


_KEYMAP = None


def build_keymap():
    """caractere -> (keycode, shift) pour la disposition clavier ACTIVE (AZERTY, QWERTY...)."""
    m = {}
    try:
        from AppKit import NSEvent
        for kc in range(128):
            for shift in (False, True):
                try:
                    ev = Quartz.CGEventCreateKeyboardEvent(None, kc, True)
                    if shift:
                        Quartz.CGEventSetFlags(ev, Quartz.kCGEventFlagMaskShift)
                    ne = NSEvent.eventWithCGEvent_(ev)
                    ch = str(ne.characters()) if ne is not None else ""
                    if len(ch) == 1 and ch not in m:
                        m[ch] = (kc, shift)
                except Exception:
                    pass
    except Exception as e:
        print("[KEY] scan clavier impossible :", e)
    return m


def zoom_step(direction):
    """Cmd + '+' (zoom avant) ou Cmd + '-' (zoom arriere), avec les bonnes touches pour ton clavier."""
    global _KEYMAP
    if _KEYMAP is None:
        _KEYMAP = build_keymap()
        print("[KEY] '+' ->", _KEYMAP.get("+"), "| '-' ->", _KEYMAP.get("-"))
    kc, sh = (_KEYMAP.get("+") or _KEYMAP.get("=") or (24, True)) if direction > 0 else (_KEYMAP.get("-") or (27, False))
    flags = Quartz.kCGEventFlagMaskCommand | (Quartz.kCGEventFlagMaskShift if sh else 0)
    for down in (True, False):
        ev = Quartz.CGEventCreateKeyboardEvent(None, kc, down)
        Quartz.CGEventSetFlags(ev, flags)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)


GAIN_X = SCREEN_W / (W * 0.64)
GAIN_Y = SCREEN_H / (H * 0.62)


class Controller:
    TAU = 0.028            # lissage du curseur (s) applique a 120 Hz, independamment des images camera

    def __init__(self):
        self.lock = threading.RLock()
        self.standby = False
        self.cursor = [SCREEN_W / 2.0, SCREEN_H / 2.0]
        self.target = list(self.cursor)
        self.offset = [0.0, 0.0]
        self.resync = True
        self.filt = OneEuro(1.0, 0.03, 6.0)
        self.hist = deque(maxlen=14)
        self.pose_votes = deque(maxlen=5)
        self.pose, self.prev_pose = "other", None
        self.fist_t = self.open_t = None
        self.open_armed = True
        self.block_until = self.mc_until = 0.0
        self.pinch_kind, self.pend_kind, self.pend_n, self.off_n, self.last_onset = None, None, 0, 0, 0.0
        self.down = self.drag = False
        self.click_count, self.last_up = 0, 0.0
        self.anchor_m, self.anchor_t = (0.0, 0.0), (0.0, 0.0)
        self.scroll_anchor, self.scroll_v = None, 0.0
        self.scale_on, self.scale_arm, self.scale_d, self.scale_ref = False, None, None, None
        self.scale_seen, self.last_step, self.scale_dir, self.scale_dir_t = 0.0, 0.0, 0, 0.0
        self._scale_pts = ((0.0, 0.0), (0.0, 0.0))
        self.rhist, self.freeze_until = deque(maxlen=8), 0.0
        self.khist, self.pinch_min = deque(maxlen=8), 9.0
        self.onsets = deque(maxlen=10)
        self._wake = threading.Event()
        self._last_move, self.vel, self.prev_f = 0.0, [0.0, 0.0], None
        self.prev_w, self.prev_wt, self._lost_t = None, 0.0, 0.0
        self.last_seen = 0.0
        self.flash_text, self.flash_until = "", 0.0
        self._stop = False
        self._th = threading.Thread(target=self._loop, daemon=True)

    # ---- fil du curseur : 120 Hz, lisse entre deux images camera
    def start(self):
        self._th.start()

    def stop(self):
        self._stop = True

    def _loop(self):
        """Fil du curseur : 120 Hz tant que ca bouge, puis ENDORMI (zero CPU) jusqu'au prochain mouvement."""
        last = time.perf_counter()
        while not self._stop:
            with self.lock:
                moving = abs(self.target[0] - self.cursor[0]) + abs(self.target[1] - self.cursor[1]) >= 0.4
            if not moving:
                self._wake.clear()
                with self.lock:
                    moving = abs(self.target[0] - self.cursor[0]) + abs(self.target[1] - self.cursor[1]) >= 0.4
                if not moving:
                    self._wake.wait(0.5)
                    last = time.perf_counter()
                    continue
            time.sleep(1.0 / 120.0)
            now = time.perf_counter()
            dt, last = now - last, now
            with self.lock:
                dx, dy = self.target[0] - self.cursor[0], self.target[1] - self.cursor[1]
                a = 1.0 - math.exp(-dt / self.TAU)
                self.cursor[0] += dx * a
                self.cursor[1] += dy * a
                self._post_move()

    def _post_move(self):
        x, y = self.pos()
        _mouse(Quartz.kCGEventLeftMouseDragged if self.down else Quartz.kCGEventMouseMoved, x, y)

    def pos(self):
        return (int(min(max(self.cursor[0], 5), SCREEN_W - 6)), int(min(max(self.cursor[1], 5), SCREEN_H - 6)))

    def set_target(self, x, y):
        with self.lock:
            self.target = [min(max(x, 5.0), SCREEN_W - 6.0), min(max(y, 5.0), SCREEN_H - 6.0)]
        self._wake.set()

    def sync_real(self):
        """Si tu as touche la vraie souris entre-temps, on repart de sa position reelle."""
        try:
            p = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
            with self.lock:
                self.cursor, self.target = [p.x, p.y], [p.x, p.y]
        except Exception:
            pass
        self.filt.reset()

    # ---- utilitaires
    def safe(self, fn, *args, **kw):
        try:
            fn(*args, **kw)
        except pyautogui.FailSafeException:
            pass
        except Exception as e:
            print("[ACTION]", e)

    def flash(self, text, now, dur=0.9):
        self.flash_text, self.flash_until = text, now + dur

    # ---- boutons : appui maintenu = glisser / redimensionner
    def press(self, now):
        with self.lock:
            self.cursor = list(self.target)                 # le clic part EXACTEMENT ou le curseur vise
            self._post_move()
            self.click_count = min(self.click_count + 1, 3) if now - self.last_up < 0.45 else 1
            x, y = self.pos()
            _mouse(Quartz.kCGEventLeftMouseDown, x, y, state=self.click_count)
            self.down, self.drag = True, False

    def release(self, now):
        with self.lock:
            if self.down:
                x, y = self.pos()
                _mouse(Quartz.kCGEventLeftMouseUp, x, y, state=self.click_count)
                self.down, self.last_up = False, now
            self.drag = False

    def double_click(self, now):
        with self.lock:
            self.cursor = list(self.target)
            self._post_move()
            x, y = self.pos()
            for s in (1, 2):
                _mouse(Quartz.kCGEventLeftMouseDown, x, y, state=s)
                _mouse(Quartz.kCGEventLeftMouseUp, x, y, state=s)
            self.click_count, self.last_up = 2, now

    def right_click(self):
        with self.lock:
            self.cursor = list(self.target)
            self._post_move()
            x, y = self.pos()
            _mouse(Quartz.kCGEventRightMouseDown, x, y, Quartz.kCGMouseButtonRight)
            _mouse(Quartz.kCGEventRightMouseUp, x, y, Quartz.kCGMouseButtonRight)

    def end_pinch(self, now):
        if self.pinch_kind == "left":
            self.release(now)
        self.pinch_kind, self.drag, self.resync = None, False, True
        self.pend_kind, self.pend_n, self.off_n = None, 0, 0
        self.khist.clear()
        self.pinch_min = 9.0

    def release_all(self, now):
        self.release(now)
        self.pinch_kind = None

    def lost(self, now):
        gap = now - self.last_seen
        self.fist_t = self.open_t = self.scroll_anchor = None
        self.scroll_v = 0.0
        self.pend_kind, self.pend_n = None, 0
        self.scale_on, self.scale_arm, self.scale_ref = False, None, None
        if gap > 0.3:                                        # vraie disparition : on oublie la pose
            self.pose_votes.clear()
            self.vel = [0.0, 0.0]
        # trou de suivi court (main qui file, flou) : le curseur continue sur sa lancee en ralentissant
        elif self.pose == "point" and not self.pinch_kind and not self.standby and gap > 0:
            dtc = now - self._lost_t if 0 < now - self._lost_t < 0.1 else 1.0 / 24.0
            self._lost_t = now
            k = math.exp(-dtc / 0.12)
            self.vel = [self.vel[0] * k, self.vel[1] * k]
            self.set_target(self.target[0] + self.vel[0] * dtc, self.target[1] + self.vel[1] * dtc)
        if self.pinch_kind and gap > 0.4:                    # tolerance si la main sort 1-2 images
            self.end_pinch(now)

    # ---- curseur (index leve) : position ABSOLUE ; recalage doux seulement apres un pincement / une veille
    def move(self, tip, now):
        nx = (tip[0] / W - 0.18) / 0.64
        ny = (tip[1] / H - 0.15) / 0.62
        tx = min(max(nx, 0.0), 1.0) * (SCREEN_W - 1)
        ty = min(max(ny, 0.0), 1.0) * (SCREEN_H - 1)
        if self.resync:
            self.sync_real()
            self.offset = [self.cursor[0] - tx, self.cursor[1] - ty]
            self.resync = False
        dtm = now - self._last_move
        self.offset = [o * math.exp(-min(max(dtm, 0.0), 0.2) / 0.2) for o in self.offset]   # l'ecart fond en ~0,4 s (avant : ~3 s)
        fx, fy = self.filt((tx + self.offset[0], ty + self.offset[1]), now)
        if self.prev_f is not None and 0 < dtm < 0.2:
            self.vel = [0.5 * self.vel[0] + 0.5 * (fx - self.prev_f[0]) / dtm,
                        0.5 * self.vel[1] + 0.5 * (fy - self.prev_f[1]) / dtm]
        self.prev_f, self._last_move = (fx, fy), now
        self.set_target(fx, fy)
        self.hist.append((now, self.target[0], self.target[1]))

    def _begin_pinch(self, kind, lm, now):
        self.onsets.append(now)
        if sum(1 for t in self.onsets if now - t < 3.0) >= 6:        # securite anti-emballement
            print("[SECURITE] trop de clics en 3 s -> veille automatique")
            self.release_all(now)
            self.standby = True
            self.flash("TOO MANY CLICKS - STANDBY", now, 1.5)
            sound("Tink")
            return
        for (t, x, y) in reversed(self.hist):                # revient ~0.12 s en arriere : le doigt a deja bouge en pincant
            if now - t >= 0.12:
                self.set_target(x, y)
                break
        partner = {"left": lm[8], "double": lm[12], "right": lm[16]}[kind]
        self.pinch_kind, self.last_onset = kind, now
        self.anchor_m = ((lm[4][0] + partner[0]) / 2.0, (lm[4][1] + partner[1]) / 2.0)
        if kind == "left":
            self.press(now)
        elif kind == "double":
            self.double_click(now)
            self.flash("DOUBLE CLICK", now)
        else:
            self.right_click()
            self.flash("RIGHT CLICK", now)
        sound("Tink")

    # ---- zoom a deux mains : on pince des deux mains, puis on ECARTE (zoom +) ou on RAPPROCHE (zoom -)
    def scale_update(self, lm1, a1, lm2, a2, now):
        if dist(lm1[0], lm2[0]) < 0.12 * W:                  # meme main detectee deux fois
            return None
        lim = 0.50 if self.scale_on else 0.34

        def cand(a):
            return a["elig"]["left"] and a["pinch"]["left"] < lim

        if not (cand(a1) and cand(a2)):
            if self.scale_on and now - self.scale_seen < 0.25:   # petite tolerance (perte d'une image)
                return self._scale_info(a1, self._scale_pts, "ZOOM", now)
            self.scale_on, self.scale_arm, self.scale_ref, self.scale_d = False, None, None, None
            return None
        self.scale_seen = self.last_seen = now
        self.release_all(now)
        self.pend_kind, self.pend_n = None, 0
        m1 = ((lm1[4][0] + lm1[8][0]) / 2.0, (lm1[4][1] + lm1[8][1]) / 2.0)
        m2 = ((lm2[4][0] + lm2[8][0]) / 2.0, (lm2[4][1] + lm2[8][1]) / 2.0)
        self._scale_pts = (m1, m2)
        d = dist(m1, m2)
        self.scale_d = d if self.scale_d is None else 0.6 * self.scale_d + 0.4 * d
        if not self.scale_on:
            if self.scale_arm is None:
                self.scale_arm = now
            prog = (now - self.scale_arm) / 0.25               # 0,25 s de maintien : evite les zooms accidentels
            if prog >= 1.0:
                self.scale_on, self.scale_ref, self.last_step = True, self.scale_d, now
                sound("Pop")
            return self._scale_info(a1, self._scale_pts, "ZOOM - HOLD BOTH PINCHES", now, min(prog, 1.0))
        step = max(22.0, 0.10 * self.scale_ref)                # un palier tous les ~10 % d'ecartement
        if now - self.last_step > 0.14:
            if self.scale_d - self.scale_ref > step:
                self._zoom(+1, now)
            elif self.scale_ref - self.scale_d > step:
                self._zoom(-1, now)
        return self._scale_info(a1, self._scale_pts, "ZOOM", now)

    def _zoom(self, direction, now):
        self.safe(zoom_step, direction)
        self.scale_ref, self.last_step = self.scale_d, now
        self.scale_dir, self.scale_dir_t = direction, now

    def _scale_info(self, a, pts, label, now, prog=0.0):
        if label == "ZOOM":
            label = ("ZOOM IN  +" if self.scale_dir > 0 else "ZOOM OUT  -") if now - self.scale_dir_t < 0.6 \
                else "ZOOM : SPREAD = IN  /  CLOSE = OUT"
        return {"label": label, "color": ORANGE, "reticle": None, "progress": prog, "pinch": False,
                "a": a, "pts": pts, "dbg": []}

    # ---- logique principale : renvoie un dict d'infos pour le HUD
    def update(self, lm, a, now):
        self.last_seen = now
        self._lost_t = 0.0
        sp = 0.0
        if self.prev_w is not None and 0 < now - self.prev_wt < 0.2:
            sp = dist(lm[0], self.prev_w) / (now - self.prev_wt)
        self.prev_w, self.prev_wt = lm[0], now
        fast = sp > 6.0 * a["s2"]                   # main qui fouette l'air : le flou fausse le pouce -> ni gel ni clic
        f, reach, pinch, elig = a["f"], a["reach"], a["pinch"], a["elig"]
        self.pose_votes.append(classify(a))                    # vote sur 5 images : pas de clignotement de pose
        top, n = Counter(self.pose_votes).most_common(1)[0]
        if n >= 3:
            self.pose = top
        pose, was = self.pose, self.prev_pose
        self.prev_pose = pose
        info = {"label": "IDLE", "color": CYAN, "reticle": None, "progress": 0.0, "pinch": False, "a": a,
                "dbg": ["POSE %s  (%d/5)" % (pose, n),
                        "REACH i%.2f m%.2f r%.2f p%.2f" % (reach["index"], reach["middle"], reach["ring"], reach["pinky"]),
                        "PINCH 2D L%.2f D%.2f R%.2f | 3D L%.2f  (clic si 2D<%.2f)" % (a["pinch2"]["left"], a["pinch2"]["double"], a["pinch2"]["right"], pinch["left"], PINCH2_ON["left"])]}
        p2, p3 = a["pinch2"], pinch
        # distance IMAGE pouce-doigt (stable), validee par la 3D : si les deux bouts de doigts sont a des
        # profondeurs tres differentes (doigts croises), ce n'est pas un pincement
        pr = {k: (p2[k] if p3[k] < 0.60 else 9.0) for k in p2}
        cand = {k: v for k, v in pr.items() if elig[k] and pose != "fist"}
        kmin = min(cand, key=cand.get) if cand else None
        rmin = cand[kmin] if kmin else 9.0
        # gel du curseur : base sur la distance IMAGE brute (lisse, sans validation 3D qui ferait osciller la mesure) ;
        # seulement si le pouce SE FERME nettement (chute en 0,2 s) ou est quasi colle, et jamais main en plein vol
        c2 = {k: v for k, v in p2.items() if elig[k] and pose != "fist"}
        k2 = min(c2, key=c2.get) if c2 else None
        r2m = c2[k2] if k2 else 9.0
        if r2m < 0.6 and not fast and any(now - t <= 0.2 and r - r2m > 0.15 for t, r in self.rhist):
            self.freeze_until = now + 0.25
        self.rhist.append((now, r2m))
        approaching = (not fast) and ((k2 is not None and r2m < PINCH2_ON[k2] + 0.04) or now < self.freeze_until)

        # ---- STANDBY : seule la main ouverte reactive le controle
        if self.standby:
            info.update(label="STANDBY - OPEN HAND TO RESUME", color=RED)
            if pose == "open":
                if self.open_t is None:
                    self.open_t = now
                p = (now - self.open_t) / 0.3
                info["progress"] = min(p, 1.0)
                if p >= 1.0:
                    self.standby, self.open_t, self.open_armed = False, None, False
                    print("[VEILLE] reprise (main ouverte)")
                    self.block_until, self.resync = now + 1.5, True
                    sound("Pop")
                    self.flash("CONTROL ACTIVE", now)
            else:
                self.open_t = None
            return info

        # ---- Pincement. Demarrage : distance image sous le seuil pendant 2 images (1 seule si le contact est net et
        # confirme en 3D). Relachement : des que les doigts s'ouvrent par rapport a la distance du pincement.
        if self.pinch_kind:
            kk = self.pinch_kind
            r = p2[kk]
            self.pinch_min = min(self.pinch_min, r)
            thr_off = max(PINCH2_ON[kk] + 0.08, min(0.55, self.pinch_min + 0.16))
            opening = any(now - t <= 0.2 and r - rk > 0.12 for t, rk in self.khist)
            far3d = p3[kk] > 0.9
            self.khist.append((now, r))
            if r > thr_off or opening or far3d or pose == "fist":
                self.off_n += 1
            else:
                self.off_n = 0
            if self.off_n >= (1 if (r > thr_off + 0.10 or opening) else 2):
                self.end_pinch(now)
        elif kmin is not None and rmin < PINCH2_ON[kmin] and not fast and now - self.last_onset > 0.25:
            if self.pend_kind == kmin:
                self.pend_n += 1
            else:
                self.pend_kind, self.pend_n = kmin, 1
            clear = rmin < 0.6 * PINCH2_ON[kmin] and p3[kmin] < 0.35
            if self.pend_n >= (1 if clear else 2):
                print("[CLIC] %s | 2D=%.2f 3D=%.2f | pose=%s | reach i/m/r/p=%.2f/%.2f/%.2f/%.2f" % (
                    kmin, rmin, p3[kmin], pose, reach["index"], reach["middle"], reach["ring"], reach["pinky"]))
                self._begin_pinch(kmin, lm, now)
                self.pend_kind, self.pend_n = None, 0
        else:
            self.pend_kind, self.pend_n = None, 0

        if self.pinch_kind:
            kind = self.pinch_kind
            labels = {"left": "HOLD / DRAG", "double": "DOUBLE CLICK", "right": "RIGHT CLICK"}
            partner = {"left": lm[8], "double": lm[12], "right": lm[16]}[kind]
            m = ((lm[4][0] + partner[0]) / 2.0, (lm[4][1] + partner[1]) / 2.0)
            info.update(label=labels[kind], color=ORANGE, pinch=True, reticle=(int(m[0]), int(m[1])))
            if kind == "left" and self.down:
                if not self.drag and math.hypot(m[0] - self.anchor_m[0], m[1] - self.anchor_m[1]) > 14:
                    self.drag, self.anchor_m, self.anchor_t = True, m, tuple(self.target)
                    self.filt.reset()
                if self.drag:                                   # deplacement relatif : la main pousse l'objet
                    fx, fy = self.filt((self.anchor_t[0] + (m[0] - self.anchor_m[0]) * GAIN_X,
                                        self.anchor_t[1] + (m[1] - self.anchor_m[1]) * GAIN_Y), now)
                    self.set_target(fx, fy)
                    info["label"] = "DRAGGING"
            self.scroll_anchor, self.fist_t, self.open_t = None, None, None
            return info

        if pose != "fist":
            self.fist_t = None
        if pose != "open":
            self.open_t = None
            self.open_armed = True

        # ---- Poing ferme 1.2 s -> pause (jamais declenche par l'index seul)
        if pose == "fist":
            if self.fist_t is None:
                self.fist_t = now
            p = (now - self.fist_t) / 1.2
            info.update(label="ENTERING STANDBY", color=ORANGE, progress=min(p, 1.0))
            if p >= 1.0:
                print("[VEILLE] poing ferme 1,2 s")
                self.standby, self.fist_t = True, None
                self.release_all(now)
                sound("Tink")
                self.flash("STANDBY", now)
            self.scroll_anchor = None
            return info

        # ---- Main ouverte 1 s -> Mission Control
        if pose == "open":
            info["label"] = "HAND OPEN"
            if self.open_armed and now > self.block_until and now > self.mc_until:
                if self.open_t is None:
                    self.open_t = now
                p = (now - self.open_t) / 1.0
                info.update(label="MISSION CONTROL", progress=min(p, 1.0))
                if p >= 1.0:
                    self.safe(pyautogui.hotkey, "ctrl", "up")
                    self.mc_until, self.open_armed, self.open_t = now + 2.5, False, None
                    sound("Pop")
                    self.flash("MISSION CONTROL", now)
            self.scroll_anchor = None
            return info

        # ---- Scroll : index + majeur leves et colles, vitesse proportionnelle et lissee (pixels)
        if pose == "scroll":
            yc = (lm[8][1] + lm[12][1]) / 2.0 / H
            if self.scroll_anchor is None:
                self.scroll_anchor = yc
            dy = yc - self.scroll_anchor
            tv = -math.copysign(min((abs(dy) - 0.04) * 900.0, 80.0), dy) if abs(dy) > 0.04 else 0.0
            self.scroll_v += (tv - self.scroll_v) * 0.35
            if abs(self.scroll_v) >= 1.0:
                self.safe(scroll_px, self.scroll_v)
            lab = "SCROLL UP" if self.scroll_v > 3 else ("SCROLL DOWN" if self.scroll_v < -3 else "SCROLL")
            info.update(label=lab, reticle=(int((lm[8][0] + lm[12][0]) / 2), int((lm[8][1] + lm[12][1]) / 2)))
            return info
        self.scroll_anchor, self.scroll_v = None, 0.0

        # ---- Curseur : index leve (les 3 autres doigts replies)
        if pose == "point":
            tip = lm[8]
            info.update(label="CURSOR", reticle=(int(tip[0]), int(tip[1])))
            if self.pend_kind or approaching:
                info["label"] = "CURSOR LOCK"                    # on fige le curseur avant le pincement
            else:
                self.move(tip, now)
        return info


# ------------------------------------------------------------------- rendu HUD
HAND_CONN = [(0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 6), (6, 7), (7, 8), (5, 9), (9, 10), (10, 11),
             (11, 12), (9, 13), (13, 14), (14, 15), (15, 16), (13, 17), (17, 18), (18, 19), (19, 20), (0, 17)]


def build_static():
    grid = np.zeros((H, W, 3), np.uint8)
    for x in range(0, W, 40):
        cv2.line(grid, (x, 0), (x, H), (60, 42, 0), 1)
    for y in range(0, H, 40):
        cv2.line(grid, (0, y), (W, y), (60, 42, 0), 1)
    for y in range(0, H, 4):
        grid[y, :, :] = np.minimum(grid[y, :, :].astype(np.int16) + (14, 8, 0), 255).astype(np.uint8)
    xs = np.linspace(-1, 1, W, dtype=np.float32)[None, :]
    ys = np.linspace(-1, 1, H, dtype=np.float32)[:, None]
    vig = np.clip(1.15 - 0.55 * (xs ** 2 + ys ** 2), 0.35, 1.0)[:, :, None]
    return grid, vig


GRID, VIGNETTE = build_static()
VIGNETTE_U8 = np.repeat((VIGNETTE * 255).astype(np.uint8), 3, axis=2)


def holo_filter(frame):
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    gray = cv2.convertScaleAbs(gray, alpha=0.85, beta=-15)
    out = cv2.merge([gray, cv2.convertScaleAbs(gray, alpha=0.6), cv2.convertScaleAbs(gray, alpha=0.1)])
    out = cv2.multiply(out, VIGNETTE_U8, scale=1.0 / 255.0)
    return cv2.add(out, GRID)


def txt(img, s, org, scale=0.45, color=CYAN, th=1):
    cv2.putText(img, ascii_txt(s), org, FONT, scale, color, th, cv2.LINE_AA)


def dim_rect(img, x0, y0, x1, y1, k=0.4):
    x0, y0, x1, y1 = max(x0, 0), max(y0, 0), min(x1, W), min(y1, H)
    img[y0:y1, x0:x1] = (img[y0:y1, x0:x1] * k).astype(np.uint8)
    cv2.rectangle(img, (x0, y0), (x1, y1), CYAN_DIM, 1)


def arc_reactor(img, cx, cy, r, t):
    x0, y0, x1, y1 = max(cx - r - 14, 0), max(cy - r - 14, 0), min(cx + r + 14, W), min(cy + r + 14, H)
    glow = np.zeros((y1 - y0, x1 - x0, 3), np.uint8)
    pulse = 0.5 + 0.5 * math.sin(t * 3.0)
    cv2.circle(glow, (cx - x0, cy - y0), int(r * 0.45 + pulse * 3), (255, 255, 120), -1, cv2.LINE_AA)
    glow = cv2.GaussianBlur(glow, (0, 0), 7)
    img[y0:y1, x0:x1] = cv2.add(img[y0:y1, x0:x1], glow)
    for k in (1.0, 0.8, 0.58):
        cv2.circle(img, (cx, cy), int(r * k), CYAN_DIM, 1, cv2.LINE_AA)
    for k in range(8):
        a = t * 70 + k * 45
        cv2.ellipse(img, (cx, cy), (int(r * 0.9), int(r * 0.9)), 0, a, a + 28, CYAN, 2, cv2.LINE_AA)
    a0 = math.radians(-t * 50)
    pts = np.array([[cx + r * 0.62 * math.cos(a0 + k * 2.0944), cy + r * 0.62 * math.sin(a0 + k * 2.0944)]
                    for k in range(3)], np.int32)
    cv2.polylines(img, [pts], True, CYAN, 1, cv2.LINE_AA)
    cv2.circle(img, (cx, cy), max(int(r * 0.22), 2), WHITE, -1, cv2.LINE_AA)


def hand_rings(img, c, size, t, color):
    r = int(size * 1.15)
    for base, rad, w, sp in ((0, r, 2, 90), (180, r, 2, 90), (0, int(r * 1.22), 1, -140), (180, int(r * 1.22), 1, -140)):
        a = t * sp + base
        cv2.ellipse(img, c, (rad, rad), 0, a, a + 90, color, w, cv2.LINE_AA)
    cv2.circle(img, c, int(r * 0.8), CYAN_DIM, 1, cv2.LINE_AA)


def reticle(img, p, t, color, pinch=False):
    x, y = p
    r = 11 if pinch else 16
    for k in range(4):
        a = t * 120 + k * 90
        cv2.ellipse(img, (x, y), (r, r), 0, a, a + 50, color, 2, cv2.LINE_AA)
    cv2.circle(img, (x, y), 3, color, -1, cv2.LINE_AA)
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        cv2.line(img, (x + dx * (r + 4), y + dy * (r + 4)), (x + dx * (r + 11), y + dy * (r + 11)), color, 1, cv2.LINE_AA)


def progress_ring(img, c, r, frac, color):
    cv2.ellipse(img, c, (r, r), -90, 0, 360 * frac, color, 3, cv2.LINE_AA)


def bar(img, x, y, w, frac, color=CYAN):
    cv2.rectangle(img, (x, y), (x + w, y + 6), CYAN_DIM, 1)
    cv2.rectangle(img, (x, y), (x + int(w * min(max(frac, 0.0), 1.0)), y + 6), color, -1)


def telemetry(img, tel, cam_name, fps):
    x, y = W - 186, 52
    dim_rect(img, x - 8, y - 16, W - 8, y + 138)
    txt(img, "SYSTEM TELEMETRY", (x, y - 3), 0.42, WHITE)
    rows = (("CPU", tel["cpu"], "%d%%" % tel["cpu"]), ("RAM", tel["ram"], "%d%%" % tel["ram"]),
            ("BAT", tel["bat"], ("%d%%" % tel["bat"]) + ("+" if tel["plug"] else "")))
    for i, (name, val, label) in enumerate(rows):
        yy = y + 20 + i * 24
        txt(img, name, (x, yy), 0.42)
        txt(img, label, (x + 126, yy), 0.42, WHITE)
        bar(img, x, yy + 6, 160, val / 100.0, RED if val > 85 and name != "BAT" else CYAN)
    txt(img, "CAM", (x, y + 96), 0.42)
    txt(img, cam_name[:22], (x + 36, y + 96), 0.4, WHITE)
    txt(img, "FPS %d" % fps, (x, y + 118), 0.42)


def P(pt):
    return int(pt[0]), int(pt[1])


def corner_brackets(img, color=CYAN, L=26, m=8):
    for (x, y, sx, sy) in ((m, m, 1, 1), (W - m, m, -1, 1), (m, H - m, 1, -1), (W - m, H - m, -1, -1)):
        cv2.line(img, (x, y), (x + sx * L, y), color, 2, cv2.LINE_AA)
        cv2.line(img, (x, y), (x, y + sy * L), color, 2, cv2.LINE_AA)


def render(frame, info, lm, ctx, mini):
    t, now, ctrl = ctx["t"], ctx["now"], ctx["ctrl"]
    img = holo_filter(frame)
    standby = ctrl.standby
    color = info["color"] if info else CYAN
    if standby:
        img = (img * 0.55).astype(np.uint8)

    if lm and info:
        for a, b in HAND_CONN:
            cv2.line(img, P(lm[a]), P(lm[b]), color, 1, cv2.LINE_AA)
        for pt in lm:
            cv2.circle(img, P(pt), 2, WHITE, -1, cv2.LINE_AA)
        hand = info["a"]["hand"]
        hand_rings(img, P(lm[9]), int(hand), t, color)
        if info["reticle"]:
            reticle(img, info["reticle"], t, color, info["pinch"])
        if info["progress"] > 0:
            progress_ring(img, P(lm[9]), int(hand * 0.6), info["progress"], color)

    for o in ctx.get("others", []):
        for a_, b_ in HAND_CONN:
            cv2.line(img, P(o[a_]), P(o[b_]), CYAN_DIM, 1, cv2.LINE_AA)
    sc = ctx.get("scale")
    if sc:
        p1, p2 = P(sc[0]), P(sc[1])
        cv2.line(img, p1, p2, ORANGE, 2, cv2.LINE_AA)
        for q in (p1, p2):
            cv2.circle(img, q, 9, ORANGE, 2, cv2.LINE_AA)
        txt(img, "%d px" % dist(p1, p2), ((p1[0] + p2[0]) // 2 - 22, (p1[1] + p2[1]) // 2 - 12), 0.5, WHITE, 1)

    corner_brackets(img, RED if standby else CYAN)
    label = info["label"] if info else ("STANDBY" if standby else "SEARCHING FOR HAND...")
    lcolor = info["color"] if info else (RED if standby else CYAN_DIM)

    if mini:
        arc_reactor(img, 34, 34, 20, t)
        txt(img, ctx["cam_name"][:26], (66, 28), 0.5, WHITE, 1)
        txt(img, "MINI  |  M = full", (66, 48), 0.45, CYAN_DIM, 1)
        txt(img, label, (18, H - 22), 0.8, lcolor, 2)
    else:
        arc_reactor(img, 66, 70, 38, t)
        txt(img, "ARC REACTOR", (28, 128), 0.42, CYAN)
        txt(img, "OUTPUT 100%%  |  %s" % ("STANDBY" if standby else "ACTIVE"), (28, 144), 0.4,
            RED if standby else WHITE)
        txt(img, "J.A.R.V.I.S.  MK LXXXV", (W // 2 - 118, 28), 0.7, WHITE, 1)
        cv2.line(img, (W // 2 - 150, 38), (W // 2 + 150, 38), CYAN_DIM, 1, cv2.LINE_AA)
        telemetry(img, ctx["tel"], ctx["cam_name"], ctx["fps"])
        dim_rect(img, 20, H - 64, W - 20, H - 28, 0.35)
        txt(img, label, (34, H - 38), 0.8, lcolor, 2)
        txt(img, "M mini | C cam | D debug | Q quit", (W - 296, H - 12), 0.4, CYAN_DIM, 1)

    if ctx.get("debug") and info and not mini:
        for i_, line_ in enumerate(info.get("dbg", [])):
            txt(img, line_, (24, 172 + i_ * 16), 0.42, WHITE, 1)

    if now < ctrl.flash_until:                       # message flash central
        s = ascii_txt(ctrl.flash_text)
        (tw, th), _ = cv2.getTextSize(s, FONT, 1.0, 2)
        cv2.putText(img, s, ((W - tw) // 2, H // 2 - 60), FONT, 1.0, ORANGE if not standby else RED, 2, cv2.LINE_AA)
    if now < ctx.get("cam_flash_until", 0):
        txt(img, "CAMERA : " + ctx["cam_name"][:30], (W // 2 - 140, H // 2 + 60), 0.6, WHITE, 1)
    return img


# --------------------------------------------------------------------- fenetre
def topmost(on):
    try:
        cv2.setWindowProperty(WIN, cv2.WND_PROP_TOPMOST, 1 if on else 0)
    except Exception:
        pass
    try:                                        # secours macOS : niveau "flottant" via AppKit
        from AppKit import (NSApplication, NSFloatingWindowLevel, NSNormalWindowLevel,
                            NSWindowCollectionBehaviorCanJoinAllSpaces,
                            NSWindowCollectionBehaviorFullScreenAuxiliary)
        for w in NSApplication.sharedApplication().windows():
            w.setLevel_(NSFloatingWindowLevel if on else NSNormalWindowLevel)
            w.setCollectionBehavior_(
                (NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary) if on else 0)
    except Exception:
        pass


def set_mode(mini):
    if mini:
        cv2.resizeWindow(WIN, *MINI_SIZE)
        cv2.moveWindow(WIN, SCREEN_W - MINI_SIZE[0] - 20, SCREEN_H - MINI_SIZE[1] - 110)
        topmost(True)
    else:
        cv2.resizeWindow(WIN, *FULL_SIZE)
        cv2.moveWindow(WIN, (SCREEN_W - FULL_SIZE[0]) // 2, max((SCREEN_H - FULL_SIZE[1]) // 2 - 20, 30))
        topmost(False)


# ------------------------------------------ cameras : ecran externe -> Continuite
def displays_info():
    """(ecran_externe_present, ecran_integre_actif). Integre inactif = capot ferme (mode clamshell)."""
    try:
        err, ids, n = Quartz.CGGetActiveDisplayList(16, None, None)
        ids = list(ids or [])
        return (any(not Quartz.CGDisplayIsBuiltin(i) for i in ids),
                any(Quartz.CGDisplayIsBuiltin(i) for i in ids))
    except Exception:
        return False, True


def av_devices():
    """Cameras video vues par AVFoundation, iPhone en Continuite compris."""
    out = []
    try:
        import AVFoundation as AVF
        types = [AVF.AVCaptureDeviceTypeBuiltInWideAngleCamera]
        for n in ("AVCaptureDeviceTypeExternal", "AVCaptureDeviceTypeContinuityCamera",
                  "AVCaptureDeviceTypeExternalUnknown", "AVCaptureDeviceTypeDeskViewCamera"):
            if hasattr(AVF, n):
                types.append(getattr(AVF, n))
        ds = AVF.AVCaptureDeviceDiscoverySession.discoverySessionWithDeviceTypes_mediaType_position_(
            types, AVF.AVMediaTypeVideo, AVF.AVCaptureDevicePositionUnspecified)
        devs = list(ds.devices())
        known = set(str(d.uniqueID()) for d in devs)
        for d in AVF.AVCaptureDevice.devicesWithMediaType_(AVF.AVMediaTypeVideo):   # filet de securite
            if str(d.uniqueID()) not in known:
                devs.append(d)
        for k, d in enumerate(devs):
            out.append({"name": str(d.localizedName()), "type": str(d.deviceType()),
                        "uid": str(d.uniqueID()), "obj": d, "order": k})
    except Exception as e:
        print("[CAM] AVFoundation :", e)
    return out


def is_continuity(d):
    n = d["name"].lower()
    return "continuity" in d["type"].lower() or "iphone" in n or "ipad" in n


def is_external_cam(d):
    return "external" in d["type"].lower() or any(k in d["name"].lower() for k in EXT_KEYS)


def preference_order(devs, ext_display, builtin_active):
    """Ecran externe branche -> iPhone (Continuite) d'abord ; sinon camera integree d'abord."""
    sel = [d for d in devs if is_selectable(d["name"]) and "deskview" not in d["type"].lower()]
    cont = [d for d in sel if is_continuity(d)]
    exts = [d for d in sel if d not in cont and is_external_cam(d)]
    built = [d for d in sel if d not in cont and d not in exts]
    if not builtin_active:                 # capot ferme : la camera integree ne voit rien
        built = []
    return (cont + exts + built) if ext_display else (built + cont + exts)


_PROBE = ("import cv2, sys, time\n"
          "c = cv2.VideoCapture(int(sys.argv[1]), cv2.CAP_AVFOUNDATION)\n"
          "[c.read() for _ in range(3)]\n"
          "time.sleep(float(sys.argv[2]))\n"
          "c.release()\n")


def build_cv_map(devs):
    """index OpenCV -> uniqueID AVFoundation, en observant quelle camera un processus fils ouvre."""
    m = {}
    if len(devs) <= 1:
        return {0: devs[0]["uid"]} if devs else m
    for i in range(len(devs)):
        p = subprocess.Popen([sys.executable, "-c", _PROBE, str(i), "5"], stdout=DEVNULL, stderr=DEVNULL)
        busy, t_end = None, time.time() + 12.0
        while time.time() < t_end and busy is None and p.poll() is None:
            time.sleep(0.3)
            for d in devs:
                try:
                    if d["obj"].isInUseByAnotherApplication():
                        busy = d["uid"]
                        break
                except Exception:
                    pass
        try:
            p.wait(timeout=10)
        except Exception:
            p.kill()
        if busy:
            m[i] = busy
    return m


def cv_index(dev, cvmap):
    inv = {u: i for i, u in cvmap.items()}
    return inv.get(dev["uid"], dev["order"])


# ------------------------------------------------------------------- programme
class Grabber(threading.Thread):
    """Lit la camera en continu dans son propre fil et ne garde que la DERNIERE image (zero retard accumule)."""

    def __init__(self, cap):
        super().__init__(daemon=True)
        self.cap = cap
        self.lock = threading.Lock()
        self.ev = threading.Event()
        self.frame, self.fid, self.t = None, 0, time.time()
        self.alive = True
        self.every = 1          # 1 = tout traiter ; 4 = au repos, la detection saute 3 images sur 4

    def run(self):
        while self.alive:
            ok, fr = self.cap.read()
            if not ok:
                time.sleep(0.01)
                continue
            fr = cv2.flip(cv2.resize(fit_169(fr), (W, H), interpolation=cv2.INTER_AREA), 1)
            with self.lock:
                self.frame, self.fid, self.t = fr, self.fid + 1, time.time()
            self.ev.set()

    def get(self, last_id):
        with self.lock:
            return (None if self.fid == last_id else self.frame), self.fid, self.t

    def stop(self):
        self.alive = False
        self.join(timeout=1.5)
        self.cap.release()


class Detector(threading.Thread):
    """Detection des mains dans un fil a part. Mode 1 main (rapide : pas de recherche de 2e main a chaque image) en
    temps normal ; une 2e instance (2 mains) verifie de temps en temps s'il y a une 2e main (zoom) puis prend le relais."""

    def __init__(self, lmk1, lmk2, grab):
        super().__init__(daemon=True)
        self.lmk1, self.lmk2, self.grab = lmk1, lmk2, grab
        self.lock = threading.Lock()
        self.out, self.oid, self.t_det, self.alive = None, 0, 0.0, True
        self.two_until, self.mode = 0.0, 1

    @staticmethod
    def _hands(res):
        hands = []
        for i, h in enumerate(res.hand_landmarks or []):
            limg = [(p.x * W, p.y * H) for p in h]
            if res.hand_world_landmarks and i < len(res.hand_world_landmarks):
                lw = [(p.x, p.y, p.z) for p in res.hand_world_landmarks[i]]
            else:
                lw = [(p.x * W, p.y * H, p.z * W) for p in h]
            hands.append((limg, lw))
        return hands

    def run(self):
        last, last_ts, n = 0, 0, 0
        while self.alive:
            self.grab.ev.wait(0.1)                                 # attente passive de la prochaine image camera
            self.grab.ev.clear()
            fr, last, ft = self.grab.get(last)
            if fr is None:
                continue
            if self.grab.every > 1 and last % self.grab.every:     # au repos : on saute 3 images sur 4
                continue
            t1 = time.perf_counter()
            mono = time.monotonic()
            two = mono < self.two_until
            n += 1
            try:
                last_ts = max(last_ts + 1, int(mono * 1000))
                img = mp.Image(image_format=mp.ImageFormat.SRGB, data=cv2.cvtColor(fr, cv2.COLOR_BGR2RGB))
                if two:
                    res = self.lmk2.detect_for_video(img, last_ts)
                else:
                    res = self.lmk1.detect_for_video(img, last_ts)
                    if res.hand_landmarks and n % 6 == 0:          # une image sur 6 : y a-t-il une 2e main ?
                        last_ts += 1
                        res2 = self.lmk2.detect_for_video(img, last_ts)
                        if len(res2.hand_landmarks or []) >= 2:
                            res, two = res2, True
                if two and len(res.hand_landmarks or []) >= 2:
                    self.two_until = mono + 1.5
            except Exception as e:
                print("[DETECT]", e)
                time.sleep(0.05)
                continue
            hands = self._hands(res)
            dt = time.perf_counter() - t1
            self.mode = 2 if mono < self.two_until else 1
            with self.lock:
                self.out, self.oid, self.t_det = (fr, hands, ft), self.oid + 1, dt

    def get(self, last_oid):
        with self.lock:
            return (None if self.oid == last_oid else self.out), self.oid

    def stop(self):
        self.alive = False
        self.grab.ev.set()
        self.join(timeout=1.5)


def main():
    if not os.path.exists(MODEL_PATH):
        print("Modele introuvable :", MODEL_PATH, "-> lance ./setup.sh pour le telecharger")
        sys.exit(1)
    say("Interface J.A.R.V.I.S. en ligne. Contrôle macOS activé.")
    sound("Pop")
    print("[CAM] statut autorisation :", request_camera_access(), "(3 = autorise)")

    def make_lmk(n):
        return vision.HandLandmarker.create_from_options(vision.HandLandmarkerOptions(
            base_options=mp_tasks.BaseOptions(model_asset_path=MODEL_PATH),
            running_mode=vision.RunningMode.VIDEO, num_hands=n,
            min_hand_detection_confidence=0.5, min_hand_presence_confidence=0.5, min_tracking_confidence=0.4))

    lmk1, lmk2 = make_lmk(1), make_lmk(2)

    cv2.namedWindow(WIN, cv2.WINDOW_NORMAL)
    mini = False
    set_mode(mini)
    ctrl = Controller()
    ctrl.start()
    tel = {"cpu": 0, "ram": 0, "bat": 100, "plug": True}
    psutil.cpu_percent(None)
    t0 = time.time()
    st = {"grab": None, "det": None, "dev": None, "devs": [], "manual": False, "sig": None,
          "last_scan": -99.0, "cvsig": None, "cvmap": {}}
    ctx = {"ctrl": ctrl, "tel": tel, "fps": 0, "cam_name": "-", "cam_flash_until": 0, "debug": False}

    def show_wait(msg):
        img = holo_filter(np.zeros((H, W, 3), np.uint8))
        corner_brackets(img)
        arc_reactor(img, W // 2, H // 2 - 30, 42, time.time() - t0)
        txt(img, msg, (24, H // 2 + 50), 0.6, WHITE, 1)
        txt(img, "Q = quit  |  M = mini", (24, H - 20), 0.42, CYAN_DIM, 1)
        cv2.imshow(WIN, cv2.resize(img, MINI_SIZE if mini else FULL_SIZE))
        cv2.waitKey(1)

    CACHE = os.path.expanduser("~/.stark_hud_cam_map.json")

    def load_cache():
        try:
            with open(CACHE) as fh:
                return {int(k): v for k, v in json.load(fh).items()}
        except Exception:
            return {}

    def save_cache(m):
        try:
            with open(CACHE, "w") as fh:
                json.dump({str(k): v for k, v in m.items()}, fh)
        except Exception:
            pass

    def drop_camera():
        if st["det"] is not None:
            st["det"].stop()
        if st["grab"] is not None:
            st["grab"].stop()
        st["grab"], st["det"], st["dev"] = None, None, None

    def switch_to(order, devs):
        drop_camera()
        if not order:
            print("[CAM] aucune camera utilisable pour l'instant")
            return
        show_wait("OPENING CAMERA : " + ascii_txt(order[0]["name"])[:30])
        cvmap = load_cache()
        builtin_ok = displays_info()[1]
        for d in order:
            known = d["uid"] in cvmap.values()
            idxs = [cv_index(d, cvmap)]
            if not known and not builtin_ok:       # capot ferme : seule l'iPhone peut fournir une image
                idxs += [i for i in range(len(devs)) if i not in idxs]
            cap = None
            for ix in idxs:
                cap = open_camera(ix)
                if cap is not None:
                    print("[CAM] index OpenCV utilise :", ix)
                    if len(devs) == 1 or not builtin_ok:     # identite certaine -> on la memorise pour les prochains demarrages
                        cvmap = {i: u for i, u in cvmap.items() if u != d["uid"] and i != ix}
                        cvmap[ix] = d["uid"]
                        save_cache(cvmap)
                    break
            if cap is not None:
                g = Grabber(cap)
                g.start()
                dtr = Detector(lmk1, lmk2, g)
                dtr.start()
                st["grab"], st["det"], st["dev"] = g, dtr, d
                ctx["cam_name"] = d["name"]
                ctx["cam_flash_until"] = time.time() + 2.0
                ctrl.lost(time.time())
                sound("Pop")
                print("[CAM] active :", d["name"], "|", d["type"])
                return
        print("[CAM] aucune camera ne fournit d'image :", [d["name"] for d in order])

    def handle_key(key):
        nonlocal mini
        if key in (ord("q"), ord("Q")):
            return True
        if key in (ord("m"), ord("M")):
            mini = not mini
            set_mode(mini)
            sound("Pop")
        if key in (ord("d"), ord("D")):
            ctx["debug"] = not ctx["debug"]
        if key in (ord("c"), ord("C")):
            cands = [d for d in st["devs"] if is_selectable(d["name"]) and "deskview" not in d["type"].lower()]
            if len(cands) > 1 and st["dev"]:
                i = next((j for j, d in enumerate(cands) if d["uid"] == st["dev"]["uid"]), -1)
                nxt = cands[(i + 1) % len(cands)]
                st["manual"] = True                        # choix manuel conserve jusqu'a un changement de materiel
                switch_to([nxt] + [d for d in cands if d is not nxt], st["devs"])
        return False

    last_oid, prev_wrist, last_tel, fps, frames, fps_t = 0, None, 0.0, 0, 0, time.time()
    last_hand_t, lost_t, prev_had, idle_mode = time.time(), 0.0, False, False
    perf = {"det": 0.0, "upd": 0.0, "render": 0.0, "show": 0.0, "n": 0}
    perf_t = time.time()
    perf_fid = 0
    try:
        while True:
            now = time.time()
            # --- surveillance : iPhone branche / ecran externe branche ou debranche (toutes les 3 s)
            if now - st["last_scan"] > 5.0:
                st["last_scan"] = now
                devs = av_devices()
                ext, built = displays_info()
                st["devs"] = devs
                sig = (tuple(sorted(d["uid"] for d in devs)), ext, built)
                changed = sig != st["sig"]
                st["sig"] = sig
                if changed:
                    st["manual"] = False                  # un changement de materiel annule le choix manuel
                    print("[CAM] config :", [d["name"] for d in devs],
                          "| ecran externe =", ext, "| ecran integre actif =", built)
                if st["grab"] is None or changed:
                    order = preference_order(devs, ext, built)
                    already_best = (st["grab"] is not None and st["dev"] is not None and order
                                    and order[0]["uid"] == st["dev"]["uid"])
                    if not already_best:
                        switch_to(order, devs)
                if st["grab"] is not None and time.time() - st["grab"].t > 3.0:   # flux fige (iPhone debranche...)
                    print("[CAM] flux perdu")
                    drop_camera()
                    st["last_scan"] = -99.0
                now = time.time()

            if st["grab"] is None:                         # en attente d'une camera (ex. iPhone endormi)
                msg = ("SEARCHING CONTINUITY CAMERA... wake / unlock your iPhone"
                       if displays_info()[0] else "SEARCHING CAMERA...")
                show_wait(msg)
                if handle_key(cv2.waitKey(30) & 0xFF):
                    break
                continue

            out, last_oid = st["det"].get(last_oid)
            if out is None:                                # pas de nouveau resultat : on garde l'interface reactive
                if handle_key(cv2.waitKey(8 if idle_mode else 3) & 0xFF):
                    break
                continue
            frame, raw_hands, ft = out
            t2 = time.perf_counter()
            t1 = t2 - st["det"].t_det
            hands = [(limg, analyse(limg, lw)) for limg, lw in raw_hands]
            if hands:                                        # --- cadence adaptative
                last_hand_t = now
                if lost_t and now - lost_t > 0.3:
                    print("[TRACK] main retrouvee apres %.0f ms" % ((now - lost_t) * 1000))
                lost_t = 0.0
            elif prev_had and not lost_t:
                lost_t = now
            prev_had = bool(hands)
            want = 4 if (ctrl.standby or (not hands and now - last_hand_t > 1.5)) else 1
            if want == 4 and not ctrl.standby and now - last_hand_t > 8.0:
                want = 8                                     # repos profond : ~4 detections/s (reveil en ~0,25 s)
            idle_mode = want > 1
            if st["grab"].every != want:
                st["grab"].every = want
            lm, info = None, None
            ctx["others"], ctx["scale"] = [], None
            if len(hands) >= 2:                                  # zoom a deux mains (2 pincements)
                sc = ctrl.scale_update(hands[0][0], hands[0][1], hands[1][0], hands[1][1], ft)
                if sc:
                    lm, info = hands[0][0], sc
                    ctx["others"], ctx["scale"] = [hands[1][0]], sc["pts"]
            if hands and info is None:
                k = 0
                if len(hands) >= 2 and prev_wrist is not None:   # on suit la meme main d'une image a l'autre
                    k = min(range(len(hands)), key=lambda i: dist(hands[i][0][0], prev_wrist))
                lm = hands[k][0]
                prev_wrist = lm[0]
                ctx["others"] = [h[0] for i, h in enumerate(hands) if i != k]
                info = ctrl.update(lm, hands[k][1], ft)
            elif not hands:
                ctrl.lost(ft)
            t3 = time.perf_counter()

            if now - last_tel > 1.5:
                tel["cpu"] = int(psutil.cpu_percent(None))
                tel["ram"] = int(psutil.virtual_memory().percent)
                b = psutil.sensors_battery()
                if b:
                    tel["bat"], tel["plug"] = int(b.percent), bool(b.power_plugged)
                last_tel = now
            frames += 1
            if now - fps_t >= 1.0:
                fps, frames, fps_t = frames, 0, now
            ctx.update(t=now - t0, now=now, fps=fps)

            img = render(frame, info, lm, ctx, mini)
            t4 = time.perf_counter()
            cv2.imshow(WIN, img)                           # la fenetre agrandit l'image elle-meme (GPU)
            key = cv2.waitKey(1) & 0xFF
            t5 = time.perf_counter()

            perf["det"] += t2 - t1
            perf["upd"] += t3 - t2
            perf["render"] += t4 - t3 - 0.0
            perf["show"] += t5 - t4
            perf["n"] += 1
            if time.time() - perf_t > 6.0 and perf["n"]:
                n = perf["n"]
                cam_fps = (st["grab"].fid - perf_fid) / (time.time() - perf_t)
                perf_fid = st["grab"].fid
                print("[PERF] camera %.0f img/s -> HUD %d img/s | detection %.1f ms (%d main%s, mode %d) | gestes %.1f ms | rendu %.1f ms | affichage %.1f ms | cadence 1/%d | retard %.0f ms" % (
                    cam_fps, n / (time.time() - perf_t), perf["det"] / n * 1000, len(hands), "s" if len(hands) > 1 else "", st["det"].mode,
                    perf["upd"] / n * 1000, perf["render"] / n * 1000, perf["show"] / n * 1000,
                    st["grab"].every, (time.time() - ft) * 1000))
                perf = {"det": 0.0, "upd": 0.0, "render": 0.0, "show": 0.0, "n": 0}
                perf_t = time.time()

            if handle_key(key):
                break
    except KeyboardInterrupt:
        pass
    finally:
        ctrl.release_all(time.time())
        ctrl.stop()
        drop_camera()
        lmk1.close()
        lmk2.close()
        cv2.destroyAllWindows()
        print("J.A.R.V.I.S. hors ligne.")


if __name__ == "__main__":
    main()
