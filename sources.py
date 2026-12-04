"""Fuentes de contenido. Cada una responde current(now) -> (clave, imagen 240x240).

La clave cambia sólo cuando cambia la imagen, así el que consume puede cachear
el JPEG (servicio) o la textura (interfaz).
"""
import itertools

import config
import layout
import metrics

_ids = itertools.count()


class Media:
    """Imagen o GIF de un archivo."""

    def __init__(self, path):
        self.clip, self.id = layout.Clip(path), next(_ids)

    def reset(self, now):
        self.clip.reset(now)

    def current(self, now):
        i, img = self.clip.current(now)
        return ("a", self.id, i), img


class Stats:
    """Medidores: la capa de widgets se redibuja cada `interval` y se compone sobre
    el frame del fondo que toque (si es un GIF sigue animado entre medio)."""

    def __init__(self, lay, interval):
        self.layout, self.interval = lay, max(0.2, interval)
        self.backdrop = layout.Backdrop(lay)
        self.id, self.n, self.last = next(_ids), 0, None
        self.layer = self.img = self.frame = None

    def reset(self, now):
        self.backdrop.reset(now)

    def current(self, now):
        if self.last is None or now - self.last >= self.interval:
            self.layer, _ = layout.widgets_layer(self.layout, metrics.read())
            self.n, self.last, self.img = self.n + 1, now, None
        i, bg = self.backdrop.current(now)
        if self.img is None or i != self.frame:
            self.img, self.frame = layout.compose(bg, self.layer), i
        return ("t", self.id, self.n, i), self.img


class Sequence:
    def __init__(self, steps):  # [(fuente, segundos)]
        self.steps = steps
        self.total = sum(s for _, s in steps)
        self.t0, self.idx = None, None

    def reset(self, now):
        self.t0, self.idx = now, None

    def current(self, now):
        if self.t0 is None:
            self.t0 = now
        e = (now - self.t0) % self.total
        for i, (src, secs) in enumerate(self.steps):
            if e < secs or i == len(self.steps) - 1:
                if i != self.idx:
                    self.idx = i
                    src.reset(now)  # cada paso arranca desde el principio
                return src.current(now)
            e -= secs


def layout_source(name, cfg):
    lay = cfg["layouts"].get(name)
    if lay is None:
        raise ValueError(f"El diseño «{name}» ya no existe")
    return Stats(lay, cfg["interval"])


def item_source(item, cfg):
    if config.layout_of(item) is not None:
        return layout_source(config.layout_of(item), cfg)
    try:
        return Media(config.item_path(item))
    except FileNotFoundError:
        raise ValueError(f"«{item}» ya no está en la biblioteca")
    except OSError as e:
        raise ValueError(f"No pude abrir «{item}»: {e}")


def build(cfg):
    """Fuente para la config actual. Lanza ValueError/OSError con un mensaje legible."""
    src = cfg["source"]
    kind = src.get("kind")
    if kind == "stats":
        return layout_source(src.get("name"), cfg)
    if kind == "media":
        return item_source(src["item"], cfg)
    if kind == "sequence":
        steps = cfg["sequences"].get(src.get("name"))
        if not steps:
            raise ValueError(f"La secuencia «{src.get('name')}» está vacía")
        return Sequence([(item_source(s["item"], cfg), max(1, s["seconds"])) for s in steps])
    raise ValueError(f"Fuente desconocida: {src}")


def describe(cfg):
    src = cfg["source"]
    if src.get("kind") == "media":
        return src["item"]
    if src.get("kind") == "sequence":
        return f"Secuencia «{src.get('name')}»"
    return src.get("name") or "Medidores"
