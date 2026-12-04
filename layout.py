"""Diseño personalizable de los medidores.

Un layout es un dict serializable:
  {"background": "#rrggbb", "background_image": <nombre en biblioteca> | None,
   "widgets": [ {"type": ..., "x": .., "y": .., "angle": 0, ...}, ... ]}
Coordenadas en píxeles de la pantalla (240x240); (x, y) es el centro del widget y
"angle" su rotación en grados, en sentido horario.

Los widgets se dibujan en una capa transparente (widgets_layer) que se compone sobre
el fondo (Backdrop), así un GIF de fondo sigue animado sin redibujar los medidores.
"""
import copy
import math
import os
import time
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

import metrics
import paths
from lcd import SIZE, fit

TYPES = {
    "gauge": "Indicador",
    "bar": "Barra",
    "value": "Valor",
    "clock": "Reloj",
    "label": "Texto",
}
GAUGE_SHAPES = {"arc": "Arco", "ring": "Anillo", "semi": "Semicírculo"}
BAR_SHAPES = {"round": "Redondeada", "square": "Recta"}
LABEL_POS = {"above": "Arriba", "below": "Abajo"}
CLOCK_FORMATS = {"%H:%M": "24 h", "%H:%M:%S": "24 h con segundos",
                 "%I:%M %p": "12 h", "%d/%m": "Fecha", "%a %d": "Día"}

ACCENT = (0, 200, 255)
TRACK = (45, 45, 55)
DIM = (160, 160, 170)
WHITE = (255, 255, 255)

DEFAULT = {
    "background": "#0a0a10",
    "background_image": None,
    "widgets": [
        {"type": "clock", "x": 120, "y": 22, "size": 26, "format": "%H:%M", "color": "#ffffff"},
        {"type": "gauge", "x": 62, "y": 105, "size": 48, "thickness": 9, "shape": "arc",
         "metric": "cpu_temp", "color": "auto"},
        {"type": "value", "x": 62, "y": 106, "size": 22, "metric": "cpu_temp", "label": "CPU",
         "color": "auto"},
        {"type": "value", "x": 62, "y": 126, "size": 11, "metric": "cpu_usage", "label": "",
         "color": "auto"},
        {"type": "gauge", "x": 178, "y": 105, "size": 48, "thickness": 9, "shape": "arc",
         "metric": "gpu_temp", "color": "auto"},
        {"type": "value", "x": 178, "y": 106, "size": 22, "metric": "gpu_temp", "label": "GPU",
         "color": "auto"},
        {"type": "value", "x": 178, "y": 126, "size": 11, "metric": "gpu_usage", "label": "",
         "color": "auto"},
        {"type": "bar", "x": 119, "y": 195, "size": 122, "thickness": 12, "shape": "round",
         "metric": "ram", "label": "RAM", "color": "#9664ff"},
    ],
}

NEW = {
    "gauge": {"type": "gauge", "size": 40, "thickness": 8, "shape": "arc",
              "metric": "cpu_temp", "color": "auto"},
    "bar": {"type": "bar", "size": 120, "thickness": 12, "shape": "round",
            "metric": "ram", "label": "RAM", "color": "#9664ff"},
    "value": {"type": "value", "size": 32, "metric": "cpu_temp", "label": "CPU", "color": "auto"},
    "clock": {"type": "clock", "size": 26, "format": "%H:%M", "color": "#ffffff"},
    "label": {"type": "label", "size": 18, "text": "Hola", "color": "#ffffff"},
}


def default():
    return copy.deepcopy(DEFAULT)


def new_widget(kind, x=120, y=120):
    return {**copy.deepcopy(NEW[kind]), "x": x, "y": y}


def migrate(lay):
    """Los indicadores de antes traían valor, dato secundario y etiqueta: se separan en
    elementos «Valor» aparte, en posiciones parecidas. Devuelve True si cambió algo."""
    out, changed = [], False
    for w in lay.get("widgets", []):
        out.append(w)
        if w.get("type") != "gauge" or not any(key in w for key in ("sub", "label", *_OLD_FONTS)):
            continue
        changed = True
        r, x, y = w.get("size", 48), w.get("x", 120), w.get("y", 120)
        fv = w.get("font_value") or round(0.46 * r)
        fs = w.get("font_sub") or round(0.23 * r)
        fl = w.get("font_label") or round(0.29 * r)
        shape = w.get("shape", "arc")
        col = w.get("color", "auto")
        # pila número / dato / etiqueta dentro de la forma (girada con ella); los textos
        # de <= 5 px estaban ocultos y no se crean
        items = []
        if fv > 5:
            items.append(({"type": "value", "size": fv, "metric": w.get("metric"), "label": "",
                           "color": col}, fv))
        if w.get("sub") and fs > 5:
            items.append(({"type": "value", "size": fs, "metric": w["sub"], "label": "",
                           "color": "auto"}, fs))
        if w.get("label") and fl > 5:
            items.append(({"type": "label", "size": fl, "text": w["label"],
                           "color": col if col != "auto" else "#00c8ff"}, fl))
        hs = [0.8 * px for _, px in items]
        cy = -0.45 * r if shape == "semi" else 0.1 * r
        cx_, cy_ = _rot(x, y, 0, cy, 0 if shape == "ring" else (w.get("angle", 0) or 0))
        yy = cy_ - (sum(hs) + 3 * (len(hs) - 1)) / 2
        for (nw, px), h in zip(items, hs):
            half = _measure("88°C" if nw["type"] == "value" else nw["text"], px)[0] / 2 + 2
            nx = min(max(cx_, half), SIZE - half)  # que no se salga de la pantalla
            out.append({**nw, "x": round(nx), "y": round(yy + h / 2)})
            yy += h + 3
        for key in ("sub", "label", *_OLD_FONTS):
            w.pop(key, None)
    lay["widgets"] = out
    return changed


_OLD_FONTS = ("font_value", "font_sub", "font_label")


def describe(w):
    t = TYPES.get(w["type"], w["type"])
    if w["type"] == "label":
        return f"{t} · {w.get('text', '')}"
    if w["type"] == "clock":
        return f"{t} · {CLOCK_FORMATS.get(w.get('format'), w.get('format'))}"
    return f"{t} · {metrics.name(w.get('metric'))}"


# ---------- dibujo ----------

_FONTS = ["/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
          "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]


@lru_cache(maxsize=256)
def font(px):
    px = max(1, int(round(px)))
    for f in _FONTS:
        if os.path.exists(f):
            return ImageFont.truetype(f, px)
    return ImageFont.load_default(px)


def hex2rgb(h, fallback=WHITE):
    try:
        h = h.lstrip("#")
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    except (AttributeError, ValueError):
        return fallback


def temp_color(t):
    if t is None or t < 60:
        return (0, 200, 255)
    if t < 80:
        return (255, 170, 0)
    return (255, 50, 50)


def color_of(w, val):
    c = w.get("color", "auto")
    if c == "auto":
        return temp_color(val) if metrics.is_temp(w.get("metric")) else ACCENT
    return hex2rgb(c)


def _union(*boxes):
    boxes = [b for b in boxes if b]
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def _text(d, xy, s, px, fill, anchor="mm"):
    if not s:
        return None
    f = font(px)
    d.text(xy, s, font=f, fill=fill, anchor=anchor)
    return d.textbbox(xy, s, font=f, anchor=anchor)


def _rot(cx, cy, dx, dy, deg):
    """(cx, cy) + (dx, dy) girado deg grados en sentido horario (y hacia abajo)."""
    a = math.radians(deg)
    c, s_ = math.cos(a), math.sin(a)
    return cx + dx * c - dy * s_, cy + dx * s_ + dy * c


def _measure(s, px):
    """(ancho, alto, dx, dy) del texto: tamaño y centro de su caja respecto del ancla "mm"."""
    l, t, r, b = font(px).getbbox(s, anchor="mm")
    return r - l, b - t, (l + r) / 2, (t + b) / 2


def _place(d, center, s, px, fill):
    """Dibuja s derecho con el centro de su caja en center."""
    if not s:
        return None
    _, _, dx, dy = _measure(s, px)
    return _text(d, (center[0] - dx, center[1] - dy), s, px, fill)


def _gauge(d, w, v, k):
    """Sólo el arco; los números se ponen aparte con elementos «Valor»."""
    x, y = w["x"] * k, w["y"] * k
    r = w.get("size", 48) * k
    t = max(1, int(w.get("thickness", 9) * k))
    shape = w.get("shape", "arc")
    start, sweep = {"arc": (135, 270), "ring": (-90, 360), "semi": (180, 180)}.get(shape, (135, 270))
    start += w.get("angle", 0) or 0
    metric = w.get("metric")
    val = v.get(metric)
    box = (x - r, y - r, x + r, y + r)
    d.arc(box, start, start + sweep, fill=TRACK, width=t)
    if val:
        frac = max(0.0, min(1.0, val / metrics.maximum(metric)))
        if frac > 0:
            d.arc(box, start, start + sweep * frac, fill=color_of(w, val), width=t)
    pts = [(x + r * math.cos(math.radians(a_)), y + r * math.sin(math.radians(a_)))
           for a_ in [start + sweep * i / 72 for i in range(73)]]
    return (min(p[0] for p in pts) - t / 2, min(p[1] for p in pts) - t / 2,
            max(p[0] for p in pts) + t / 2, max(p[1] for p in pts) + t / 2)


def _capsule(cx, cy, s0, s1, hh, rounded, ang):
    """Polígono de una barra a lo largo del eje girado ang, de s0 a s1, medio grosor hh."""
    u = (math.cos(math.radians(ang)), math.sin(math.radians(ang)))
    n = (-u[1], u[0])
    loc = []
    if rounded and s1 - s0 >= 2 * hh:
        for i in range(13):
            a_ = math.radians(-90 + 180 * i / 12)
            loc.append((s1 - hh + hh * math.cos(a_), hh * math.sin(a_)))
        for i in range(13):
            a_ = math.radians(90 + 180 * i / 12)
            loc.append((s0 + hh + hh * math.cos(a_), hh * math.sin(a_)))
    else:
        loc = [(s0, -hh), (s1, -hh), (s1, hh), (s0, hh)]
    return [(cx + a_ * u[0] + b_ * n[0], cy + a_ * u[1] + b_ * n[1]) for a_, b_ in loc]


def _bar(d, w, v, k):
    x, y = w["x"] * k, w["y"] * k
    bw, h = w.get("size", 122) * k, w.get("thickness", 12) * k
    ang = (w.get("angle", 0) or 0) % 360
    rounded = w.get("shape", "round") == "round"
    rad = h / 2 if rounded else 0
    metric = w.get("metric")
    val = v.get(metric)
    col = color_of(w, val)
    track = _capsule(x, y, -bw / 2, bw / 2, h / 2, rounded, ang)
    d.polygon(track, fill=TRACK)
    if val:
        frac = max(0.0, min(1.0, val / metrics.maximum(metric)))
        if frac > 0:
            d.polygon(_capsule(x, y, -bw / 2, -bw / 2 + max(2 * rad + 1, bw * frac), h / 2, rounded, ang),
                      fill=col)
    # etiqueta y valor derechos, pegados a cada punta, sin pisar la barra
    px = max(h * 1.05, 9 * k)
    u = (math.cos(math.radians(ang)), math.sin(math.radians(ang)))
    boxes = []
    for s_, sign, fill in ((w.get("label", ""), -1, DIM), (metrics.fmt(metric, val), 1, WHITE)):
        if not s_:
            continue
        tw, th, _, _ = _measure(s_, px)
        dist = bw / 2 + 6 * k + abs(u[0]) * tw / 2 + abs(u[1]) * th / 2
        boxes.append(_place(d, (x + sign * u[0] * dist, y + sign * u[1] * dist), s_, px, fill))
    tb = (min(p[0] for p in track), min(p[1] for p in track), max(p[0] for p in track), max(p[1] for p in track))
    return _union(tb, *boxes)


def _value(d, w, v, k):
    x, y, s = w["x"] * k, w["y"] * k, w.get("size", 32) * k
    metric = w.get("metric")
    val = v.get(metric)
    b1 = _text(d, (x, y), metrics.fmt(metric, val), s, WHITE)
    ly = y + 0.72 * s if w.get("label_pos") == "below" else y - 0.8 * s
    b2 = _text(d, (x, ly), w.get("label", ""), 0.38 * s, color_of(w, val))
    return _union(b1, b2)


def _clock(d, w, v, k):
    c = hex2rgb(w.get("color")) if w.get("color", "auto") != "auto" else WHITE
    return _text(d, (w["x"] * k, w["y"] * k), time.strftime(w.get("format", "%H:%M")),
                 w.get("size", 26) * k, c)


def _label(d, w, v, k):
    c = hex2rgb(w.get("color")) if w.get("color", "auto") != "auto" else WHITE
    return _text(d, (w["x"] * k, w["y"] * k), w.get("text", ""), w.get("size", 18) * k, c)


DRAW = {"gauge": _gauge, "bar": _bar, "value": _value, "clock": _clock, "label": _label}


class Clip:
    """Imagen o GIF de un archivo. Los cuadros se leen a medida que se muestran: en
    memoria queda sólo el actual, sin importar el largo del GIF."""

    def __init__(self, path, px=SIZE):
        self.im, self.px = Image.open(path), px
        self.n = getattr(self.im, "n_frames", 1)
        self.until = None  # cuándo termina el cuadro actual
        self._load(0)

    def _load(self, i):
        self.im.seek(i)
        self.img = fit(self.im, self.px)
        self.i = i

    def _show(self, i):
        try:
            self._load(i)
        except Exception:  # archivo cortado o pisado mientras se muestra: se repite lo sano
            self.n = self.i + 1

    def _duration(self):
        return max(0.02, self.im.info.get("duration", 100) / 1000)

    def reset(self, now):
        self.until = None
        if self.i:
            self._show(0)

    def current(self, now):
        """(índice de cuadro, imagen RGB)."""
        if self.n > 1:
            # tras una pausa sigue desde donde estaba: saltar lejos en un GIF es lento
            if self.until is None or now > self.until + 1:
                self.until = now + self._duration()
            while now >= self.until:
                self._show((self.i + 1) % self.n)
                self.until += self._duration()
        return self.i, self.img


@lru_cache(maxsize=4)
def _clip(name, mtime, px):
    """Compartido entre Backdrops: recrear uno no reinicia la animación."""
    return Clip(os.path.join(paths.LIBRARY, name), px)


class Backdrop:
    """Fondo de un layout: color o imagen, animado si es un GIF."""

    def __init__(self, lay, out=SIZE):
        self.clip = None
        bg = lay.get("background_image")
        if bg:
            try:
                self.clip = _clip(bg, os.path.getmtime(os.path.join(paths.LIBRARY, bg)), out)
            except OSError:
                pass
        if not self.clip:
            self.img = Image.new("RGB", (out, out), hex2rgb(lay.get("background"), (10, 10, 16)))

    @property
    def animated(self):
        return self.clip is not None and self.clip.n > 1

    def reset(self, now):
        if self.clip:
            self.clip.reset(now)

    def current(self, now):
        """(índice de cuadro, imagen RGB)."""
        return self.clip.current(now) if self.clip else (0, self.img)


def _rotated_box(b, cx, cy, deg):
    pts = [_rot(cx, cy, px - cx, py - cy, deg) for px in (b[0], b[2]) for py in (b[1], b[3])]
    return (min(p[0] for p in pts), min(p[1] for p in pts),
            max(p[0] for p in pts), max(p[1] for p in pts))


def widgets_layer(layout, values, out=SIZE, ss=2, selected=None):
    """Capa RGBA transparente out x out con los widgets y sus cajas (coordenadas 240x240)."""
    px = int(out * ss)
    k = px / SIZE
    img = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    boxes = []
    for w in layout.get("widgets", []):
        ang = (w.get("angle", 0) or 0) % 360
        try:
            if ang and w["type"] not in ("gauge", "bar"):  # esos giran por su cuenta
                cx, cy = w["x"] * k, w["y"] * k
                tmp = Image.new("RGBA", (px, px), (0, 0, 0, 0))
                b = DRAW[w["type"]](ImageDraw.Draw(tmp), w, values, k)
                img.alpha_composite(tmp.rotate(-ang, resample=Image.BICUBIC, center=(cx, cy)))
                b = _rotated_box(b, cx, cy, ang) if b else None
            else:
                b = DRAW[w["type"]](d, w, values, k)
        except (KeyError, ValueError, TypeError, ZeroDivisionError):
            b = None
        boxes.append(tuple(c / k for c in b) if b else (w.get("x", 0) - 5, w.get("y", 0) - 5,
                                                         w.get("x", 0) + 5, w.get("y", 0) + 5))
    if selected is not None and 0 <= selected < len(boxes):
        p = 4
        b = boxes[selected]
        d.rounded_rectangle(((b[0] - p) * k, (b[1] - p) * k, (b[2] + p) * k, (b[3] + p) * k),
                            radius=5 * k, outline=(53, 132, 228), width=max(1, int(1.5 * k)))
    if px != out:
        img = img.resize((out, out), Image.LANCZOS)
    return img, boxes


def compose(bg, layer):
    """Fondo RGB + capa de widgets -> imagen RGB."""
    return Image.alpha_composite(bg.convert("RGBA"), layer).convert("RGB")


def render(layout, values, out=SIZE, ss=2, selected=None, now=0.0):
    """Devuelve (imagen RGB out x out, cajas de cada widget en coordenadas 240x240)."""
    layer, boxes = widgets_layer(layout, values, out, ss, selected)
    return compose(Backdrop(layout, out).current(now)[1], layer), boxes


def hit(boxes, x, y):
    """Índice del widget bajo (x, y), el de más arriba primero."""
    for i in range(len(boxes) - 1, -1, -1):
        b = boxes[i]
        if b[0] - 3 <= x <= b[2] + 3 and b[1] - 3 <= y <= b[3] + 3:
            return i
    return None
