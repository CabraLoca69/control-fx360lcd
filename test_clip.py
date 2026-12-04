"""Tests de layout.Clip, sources.Media/Sequence y el Clip compartido de Backdrop."""
import os
import random
import tempfile
import unittest
from unittest import mock

from PIL import Image

import layout
import paths
import sources

PX = 16


def _guardar_gif(ruta, cuadros, ms=100):
    cuadros[0].save(ruta, save_all=True, append_images=cuadros[1:], duration=ms, loop=0)


class TestClip(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.object(paths, "LIBRARY", self.tmp.name)
        p.start()
        self.addCleanup(p.stop)
        layout._clip.cache_clear()
        self.addCleanup(layout._clip.cache_clear)
        # 5 cuadros de colores sólidos distintos, 100 ms cada uno
        self.gif = os.path.join(self.tmp.name, "a.gif")
        _guardar_gif(self.gif, [Image.new("RGB", (PX, PX), (50 * i, 255 - 50 * i, 10)) for i in range(5)])

    def test_orden_y_vuelta(self):
        c = layout.Clip(self.gif, PX)
        idx = [c.current(t)[0] for t in (0.0, 0.15, 0.25, 0.35, 0.45, 0.55, 0.65)]
        self.assertEqual(idx, [0, 1, 2, 3, 4, 0, 1])
        i, img = c.current(0.75)
        self.assertEqual((i, img.mode, img.getpixel((0, 0))[0] // 50), (2, "RGB", 2))

    def test_pausa_larga_sigue_donde_estaba(self):
        c = layout.Clip(self.gif, PX)
        c.current(0.0)
        self.assertEqual(c.current(0.25)[0], 2)
        self.assertEqual(c.current(500.03)[0], 2)  # no salta
        self.assertEqual(c.current(500.15)[0], 3)

    def test_gif_cortado(self):
        rnd = random.Random(1)
        ruido = [Image.frombytes("RGB", (64, 64), rnd.randbytes(64 * 64 * 3))
                 for _ in range(6)]
        ruta = os.path.join(self.tmp.name, "roto.gif")
        _guardar_gif(ruta, ruido)
        datos = open(ruta, "rb").read()
        with open(ruta, "wb") as f:
            f.write(datos[: len(datos) * 6 // 10])
        c = layout.Clip(ruta, PX)
        idx = [c.current(0.05 + 0.1 * k)[0] for k in range(40)]
        self.assertGreater(len(set(idx)), 1)
        self.assertLess(max(idx), 5)
        self.assertGreater(idx.count(0), 1)  # vuelve a empezar tras el último cuadro sano

    def test_archivo_pisado_mientras_se_muestra(self):
        rnd = random.Random(1)
        ruta = os.path.join(self.tmp.name, "pisado.gif")
        _guardar_gif(ruta, [Image.frombytes("RGB", (64, 64), rnd.randbytes(64 * 64 * 3)) for _ in range(6)])
        c = layout.Clip(ruta, PX)
        c.current(0.0)
        c.current(0.15)
        open(ruta, "wb").close()
        for k in range(20):
            c.current(0.25 + 0.1 * k)
        c.reset(3.0)
        self.assertEqual(c.current(3.0)[1].size, (PX, PX))

    def test_imagen_fija(self):
        ruta = os.path.join(self.tmp.name, "f.png")
        Image.new("RGB", (40, 20), (1, 2, 3)).save(ruta)
        c = layout.Clip(ruta, PX)
        for t in (0.0, 5.0, 1000.0):
            i, img = c.current(t)
            self.assertEqual((i, img.size, img.getpixel((3, 3))), (0, (PX, PX), (1, 2, 3)))

    def test_sequence_gif_arranca_en_cero(self):
        fija = os.path.join(self.tmp.name, "f.png")
        Image.new("RGB", (PX, PX), (9, 9, 9)).save(fija)
        gif, png = sources.Media(self.gif), sources.Media(fija)
        gif.clip.px = png.clip.px = PX
        seq = sources.Sequence([(gif, 0.35), (png, 0.5)])
        self.assertEqual(seq.current(0.0)[0][2], 0)
        self.assertEqual(seq.current(0.25)[0][2], 2)
        self.assertEqual(seq.current(0.45)[0][:2], png.current(0.45)[0][:2])  # paso 2
        # segunda vuelta (total 0.85): el GIF vuelve al cuadro 0
        self.assertEqual(seq.current(0.88)[0][2], 0)
        self.assertEqual(seq.current(1.03)[0][2], 1)

    def test_backdrop_recreado_no_reinicia(self):
        lay = {"background_image": "a.gif"}
        b1 = layout.Backdrop(lay, PX)
        b1.current(0.0)
        self.assertEqual(b1.current(0.25)[0], 2)
        b2 = layout.Backdrop(lay, PX)
        self.assertIs(b1.clip, b2.clip)
        self.assertEqual(b2.current(0.27)[0], 2)


if __name__ == "__main__":
    unittest.main()
