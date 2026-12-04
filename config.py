"""Config compartida entre la interfaz y el servicio, biblioteca y estado."""
import copy
import fcntl
import json
import os
import shutil

import layout
import paths

MEDIA_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")
STATS = "stats:"  # prefijo de los ítems que son diseños de medidores: "stats:<nombre>"
FIRST_LAYOUT = "Medidores"

DEFAULTS = {
    "enabled": False,               # si el servicio debe transmitir
    # {"kind":"stats","name":diseño} | {"kind":"media","item":n} | {"kind":"sequence","name":n}
    "source": {"kind": "stats", "name": FIRST_LAYOUT},
    "brightness": 100,
    "rotate": 0,
    "interval": 1.0,                # refresco de los medidores (s)
    "sequences": {},                # nombre -> [{"item": n | "stats:<diseño>", "seconds": s}]
    "layouts": {FIRST_LAYOUT: layout.DEFAULT},  # nombre -> diseño de medidores
}


def load():
    cfg = copy.deepcopy(DEFAULTS)
    try:
        with open(paths.CONFIG) as f:
            data = json.load(f)
        cfg.update({k: v for k, v in data.items() if k in DEFAULTS})
        if "layouts" not in data and isinstance(data.get("layout"), dict):
            cfg["layouts"] = {FIRST_LAYOUT: data["layout"]}  # config de antes: un solo diseño
    except (OSError, ValueError):
        pass
    if not cfg["layouts"]:
        cfg["layouts"] = {FIRST_LAYOUT: layout.default()}
    for lay in cfg["layouts"].values():
        layout.migrate(lay)  # indicadores viejos con texto -> indicador + valores
    first = next(iter(cfg["layouts"]))
    for seq in cfg["sequences"].values():  # ítem viejo "stats" -> primer diseño
        for st in seq:
            if st["item"] == "stats":
                st["item"] = layout_item(first)
    src = cfg["source"]
    if src.get("kind") == "stats" and src.get("name") not in cfg["layouts"]:
        cfg["source"] = {"kind": "stats", "name": first}
    return cfg


# ---------- diseños de medidores ----------

def layout_item(name):
    return STATS + name


def layout_of(item):
    """Nombre del diseño si el ítem es uno, si no None."""
    return item[len(STATS):] if item.startswith(STATS) else None


def unique(base, taken):
    name, n = base, 2
    while name in taken:
        name, n = f"{base} {n}", n + 1
    return name


def _replace_item(cfg, old, new):
    """Cambia (o con new=None quita) un ítem en secuencias y fuente."""
    for seq in cfg["sequences"].values():
        if new is None:
            seq[:] = [s for s in seq if s["item"] != old]
        else:
            for s in seq:
                if s["item"] == old:
                    s["item"] = new


def rename_layout(cfg, old, new):
    cfg["layouts"] = {(new if k == old else k): v for k, v in cfg["layouts"].items()}
    _replace_item(cfg, layout_item(old), layout_item(new))
    if cfg["source"] == {"kind": "stats", "name": old}:
        cfg["source"] = {"kind": "stats", "name": new}


def delete_layout(cfg, name):
    del cfg["layouts"][name]
    if not cfg["layouts"]:
        cfg["layouts"][FIRST_LAYOUT] = layout.default()
    _replace_item(cfg, layout_item(name), None)
    if cfg["source"] == {"kind": "stats", "name": name}:
        cfg["source"] = {"kind": "stats", "name": next(iter(cfg["layouts"]))}


def save(cfg):
    os.makedirs(paths.CONFIG_DIR, exist_ok=True)
    tmp = paths.CONFIG + ".tmp"
    with open(tmp, "w") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
    os.replace(tmp, paths.CONFIG)  # atómico: el servicio nunca lee un archivo a medias


def mtime():
    try:
        return os.stat(paths.CONFIG).st_mtime_ns
    except OSError:
        return None


# ---------- biblioteca ----------

def library():
    try:
        names = os.listdir(paths.LIBRARY)
    except OSError:
        return []
    files = [n for n in names if n.lower().endswith(MEDIA_EXT)]
    return sorted(files, key=lambda n: os.path.getmtime(os.path.join(paths.LIBRARY, n)), reverse=True)


def item_path(name):
    return os.path.join(paths.LIBRARY, name)


def add_to_library(src):
    """Copia un archivo a la biblioteca y devuelve su nombre ahí."""
    os.makedirs(paths.LIBRARY, exist_ok=True)
    base = os.path.basename(src).replace(":", "_")
    stem, ext = os.path.splitext(base)
    name, n = base, 2
    while os.path.exists(item_path(name)):
        name, n = f"{stem}-{n}{ext}", n + 1
    shutil.copy2(src, item_path(name))
    return name


def rename_in_library(cfg, old, stem):
    """Renombra un archivo (se mantiene la extensión) y lo actualiza donde se use.
    Devuelve el nombre nuevo. Lanza ValueError con un mensaje legible."""
    stem = stem.strip()
    if not stem or "/" in stem or stem.startswith(".") or stem.startswith(STATS):
        raise ValueError("Nombre no válido")
    new = stem + os.path.splitext(old)[1]
    if new == old:
        return old
    if os.path.exists(item_path(new)):
        raise ValueError(f"Ya existe «{new}»")
    os.rename(item_path(old), item_path(new))
    _replace_item(cfg, old, new)
    if cfg["source"] == {"kind": "media", "item": old}:
        cfg["source"] = {"kind": "media", "item": new}
    for lay in cfg["layouts"].values():
        if lay.get("background_image") == old:
            lay["background_image"] = new
    return new


def remove_from_library(cfg, name):
    try:
        os.remove(item_path(name))
    except OSError:
        pass
    _replace_item(cfg, name, None)
    if cfg["source"] == {"kind": "media", "item": name}:
        cfg["source"] = {"kind": "stats", "name": next(iter(cfg["layouts"]))}
    for lay in cfg["layouts"].values():
        if lay.get("background_image") == name:
            lay["background_image"] = None


# ---------- estado del servicio ----------

def write_status(state, msg=""):
    os.makedirs(paths.RUNTIME, exist_ok=True)
    tmp = paths.STATUS + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"state": state, "msg": msg, "pid": os.getpid()}, f)
    os.replace(tmp, paths.STATUS)


def read_status():
    try:
        with open(paths.STATUS) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"state": "stopped", "msg": ""}


def device_lock():
    """Lock exclusivo sobre la pantalla (servicio o CLI). None si ya lo tiene otro."""
    os.makedirs(paths.RUNTIME, exist_ok=True)
    fd = os.open(paths.LOCK, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
    except BlockingIOError:
        os.close(fd)
        return None
