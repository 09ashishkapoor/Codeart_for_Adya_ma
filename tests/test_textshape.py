"""Joined scripts must be shaped, and plain text must stay with Pillow."""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

import overlay  # noqa: E402
import textshape  # noqa: E402

BOX = "\uffff"  # never assigned, so every font draws its empty box


class TextShapeTests(unittest.TestCase):
    def setUp(self):
        self.latin = overlay.find_overlay_font(60)
        self.font = textshape.font_for(self.latin, "क")
        name = os.path.basename(textshape._file(self.font)).casefold()
        if "nirmala" not in name and "devanagari" not in name and "mangal" not in name:
            self.skipTest("no Devanagari font installed")

    def test_conjuncts_join_and_vowel_signs_take_their_place(self):
        # Drawn letter by letter, both would be as wide as their parts.
        joined = textshape.text_width(self.font, "द्या")
        self.assertLess(joined, float(self.font.getlength("द्या")) * 0.95)
        shaped = textshape._shape("कि", textshape._file(self.font), 60)[0]
        plain = Image.new("L", shaped.size)
        ImageDraw.Draw(plain).text((30, 0), "कि", font=self.font, fill=255)
        self.assertNotEqual(shaped.getbbox(), plain.getbbox())

    def test_latin_face_is_replaced_only_for_text_it_cannot_draw(self):
        self.assertIs(textshape.font_for(self.latin, "Jai Ma"), self.latin)
        self.assertIsNot(self.font, self.latin)
        self.assertEqual(self.font.size, self.latin.size)
        self.assertIs(textshape.font_for(self.font, "माँ"), self.font)

    def test_plain_text_is_pixel_identical_to_pillow(self):
        ours, pillow = (Image.new("RGBA", (400, 100)) for _ in range(2))
        textshape.draw_text(ours, (9.4, 3), "Jai Ma", self.latin, (250, 240, 230, 200))
        ImageDraw.Draw(pillow).text((9.4, 3), "Jai Ma", font=self.latin,
                                    fill=(250, 240, 230, 200), anchor="la")
        self.assertEqual(ours.tobytes(), pillow.tobytes())

    def test_every_overlay_draws_devanagari_instead_of_boxes(self):
        frame = np.zeros((960, 540, 3), np.uint8)
        words, boxes = "आद्या माँ", BOX * 4 + " " + BOX * 3
        for draw in (lambda t: overlay.apply_text(frame, [t], font=self.latin),
                     lambda t: overlay.apply_hud(frame, t),
                     lambda t: overlay.apply_end_card(frame, t, font=self.latin)):
            self.assertGreater(int(draw(words).max()), 100)
            self.assertFalse(np.array_equal(draw(words), draw(boxes)))

    def test_mantra_stays_above_the_hud(self):
        frame = np.zeros((1920, 1080, 3), np.uint8)

        def rows(**config):
            assets = overlay.build_overlay_assets(overlay.overlay_config(**config))
            drawn = overlay.compose(frame, 90, assets, fps=30, frame_count=300)
            return np.flatnonzero(drawn.max(axis=(1, 2)) > 60)

        alone = rows(hud="ॐ")
        both = rows(hud="ॐ", mantra="श्री")
        self.assertLess(both[both < alone[0]].max(), alone[0] - 5)
        self.assertEqual(alone[-1], both[-1])


if __name__ == "__main__":
    unittest.main()
