"""P1 edge/glyph quality: silhouette, variation, contrast, braille, cells."""

from __future__ import annotations

import unittest

import numpy as np
from PIL import Image, ImageDraw

import ascii_reel as reel
from look import look_from_values
from tests.test_ascii_reel import synthetic_portrait


def subject_mask():
    mask = Image.new("L", (reel.W, reel.H), 0)
    draw = ImageDraw.Draw(mask)
    draw.ellipse((220, 260, 860, 1560), fill=255)
    return mask


class P1Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = synthetic_portrait()

    def context(self, **values):
        return reel.build_context(
            self.source, frame_count=3, seed=1234,
            look=look_from_values(values) if values else None,
        )

    def test_silhouette_needs_a_mask_and_changes_the_frame(self):
        without = self.context()
        self.assertIsNone(without.silhouette)
        mask = subject_mask()
        on = reel.build_context(
            self.source, frame_count=3, seed=1234, mask=mask,
            look=look_from_values({"mode": "ramp"}),
        )
        off = reel.build_context(
            self.source, frame_count=3, seed=1234, mask=mask,
            look=look_from_values({"mode": "ramp", "silhouette": 0}),
        )
        self.assertIsNotNone(on.silhouette)
        self.assertGreaterEqual(int(on.silhouette.max()), 0)
        self.assertFalse(np.array_equal(
            reel.render_frame(0, on), reel.render_frame(0, off)
        ))

    def test_variation_is_stable_per_cell_and_contrast_changes_choice(self):
        varied = self.context(mode="ramp", variation=1, contrast=0)
        plain = self.context(mode="ramp", variation=0, contrast=0)
        self.assertFalse(np.array_equal(
            reel.render_frame(1, varied), reel.render_frame(1, plain)
        ))
        self.assertTrue(np.array_equal(
            reel.render_frame(1, varied), reel.render_frame(1, varied)
        ))
        contrast = self.context(mode="ramp", contrast=1, variation=0)
        self.assertFalse(np.array_equal(
            reel.render_frame(1, contrast), reel.render_frame(1, plain)
        ))

    def test_braille_atlas_and_mode_render_distinct_detail(self):
        atlas = reel.build_braille_atlas()
        self.assertEqual(atlas.shape, (256, reel.CH, reel.CW))
        self.assertEqual(float(atlas.max()), 1.0)
        braille = self.context(mode="braille")
        ramp = self.context(mode="ramp")
        self.assertIsNotNone(braille.braille_atlas)
        frame = reel.render_frame(1, braille)
        self.assertEqual(frame.shape, (reel.H, reel.W, 3))
        self.assertGreater(int(frame.max()), 0)
        self.assertFalse(np.array_equal(frame, reel.render_frame(1, ramp)))

    def test_anisotropic_cells_change_the_grid_without_breaking_render(self):
        wide = self.context(cell_width=10, cell_height=9)
        self.assertEqual((wide.grid.cell_width, wide.grid.cell_height), (10, 9))
        self.assertEqual(wide.grid.cols, reel.W // 10)
        self.assertEqual(wide.grid.rows, reel.H // 9)
        frame = reel.render_frame(1, wide)
        self.assertEqual(frame.shape, (reel.H, reel.W, 3))
        with self.assertRaises(reel.StudioError):
            look_from_values({"cell_width": 17})
        with self.assertRaises(reel.StudioError):
            reel._grid(0, 12)


if __name__ == "__main__":
    unittest.main()


class BrailleDefaultTests(unittest.TestCase):
    def test_braille_is_default_and_ramp_is_explicit(self):
        from look import DEFAULT_LOOK
        self.assertEqual(DEFAULT_LOOK.mode, "braille")
        self.assertEqual(look_from_values({}).mode, "braille")
        self.assertEqual(look_from_values({"mode": "ramp"}).mode, "ramp")

    def test_texture_flags_override_the_braille_default(self):
        source = synthetic_portrait()
        braille = reel.build_context(
            source, frame_count=3, seed=1234,
            look=look_from_values({"texture": "hatch"}),
        )
        ramp = reel.build_context(
            source, frame_count=3, seed=1234,
            look=look_from_values({"texture": "hatch", "mode": "ramp"}),
        )
        np.testing.assert_array_equal(
            reel.render_frame(1, braille), reel.render_frame(1, ramp)
        )


class BrailleRevealTests(unittest.TestCase):
    def test_braille_reveal_starts_black_and_finishes_like_the_normal_frame(self):
        source = synthetic_portrait()
        look = look_from_values({"mode": "braille"})
        normal = reel.build_context(
            source, frame_count=23, seed=1234, look=look
        )
        reveal = reel.build_context(
            source, frame_count=23, seed=1234, look=look,
            reveal_seconds=0.5, focus=(0.5, 0.36),
        )
        self.assertLess(float(reel.render_frame(0, reveal).mean()), 1.0)
        np.testing.assert_array_equal(
            reel.render_frame(15, reveal), reel.render_frame(15, normal)
        )

    def test_reveal_fades_the_atmosphere_instead_of_switching_it_on(self):
        source = synthetic_portrait()
        air = look_from_values({"smoke": "2", "rays": "0.5"})
        bare = look_from_values({"smoke": "0", "rays": "0"})

        def context(look, reveal):
            return reel.build_context(
                source, frame_count=23, seed=1234, look=look,
                reveal_seconds=0.5 if reveal else 0.0, focus=(0.5, 0.36),
            )

        air_reveal, bare_reveal = context(air, True), context(bare, True)
        air_normal, bare_normal = context(air, False), context(bare, False)
        index = air_reveal.reveal.frame_count - 1
        progress = min(
            1.0, (index / float(air_reveal.timing.fps)) / air_reveal.reveal.seconds
        )
        faded = float(
            reel.render_frame(index, air_reveal).mean()
            - reel.render_frame(index, bare_reveal).mean()
        )
        full = float(
            reel.render_frame(index, air_normal).mean()
            - reel.render_frame(index, bare_normal).mean()
        )
        self.assertGreater(full, 1.0)
        # Same loop phase, so the only difference is the reveal fade.  Before the
        # fix the atmosphere was skipped entirely until the reveal ended, which
        # read as the picture snapping on in one frame.
        self.assertAlmostEqual(faded / full, progress, delta=0.03)
        np.testing.assert_array_equal(
            reel.render_frame(air_reveal.reveal.frame_count, air_reveal),
            reel.render_frame(air_reveal.reveal.frame_count, air_normal),
        )


class BrailleToneTests(unittest.TestCase):
    """Braille dots must follow the subject's own pixels.

    A per-cell density ladder used to average each 2x4 block into a rung, which
    lifted every faint cell into a dot and mossed the frame with grey speckle.
    Tone is judged per subcell at an absolute cut-off again, so paper stays
    black and dot placement keeps edges and fine detail.
    """

    def indices(self, value, lo=0.0, hi=1.0):
        source = Image.new("RGB", (reel.W, reel.H), value)
        normalization = reel.Normalization(
            lo, hi, 1000, 0.0, 1.0, 0.5, 0.1, "subject_mask"
        )
        return reel._braille_indices(
            source, 1.0, 0.0, 0.0, reel._grid(), 0.0, normalization
        )

    def dots(self, value):
        table = np.unpackbits(
            np.arange(256, dtype=np.uint8)[:, None], axis=1
        ).sum(axis=1)
        return int(table[self.indices(value)].sum())

    def test_paper_tone_stays_black(self):
        self.assertEqual(int(self.indices((5, 5, 5)).max()), 0)

    def test_cutoff_is_absolute_luminance(self):
        cutoff = int(round(reel.BRAILLE_TONE_CUTOFF * 255))
        self.assertEqual(int(self.indices((cutoff - 2,) * 3).max()), 0)
        self.assertGreater(int(self.indices((cutoff + 2,) * 3).max()), 0)

    def test_uniform_swatch_fills_every_dot(self):
        # Above the cut-off every one of a cell's eight subcells is inked.
        self.assertEqual(int(self.indices((180, 180, 180)).min()), 255)

    def test_dot_placement_follows_the_source_pixels(self):
        # A sharp left/right split must stay a split: averaging a cell into a
        # rung would ring the whole cell instead of following the edge.
        source = Image.new("RGB", (reel.W, reel.H), (0, 0, 0))
        source.paste(Image.new("RGB", (reel.W // 2, reel.H), (200, 200, 200)),
                     (reel.W // 2, 0))
        indices = reel._braille_indices(source, 1.0, 0.0, 0.0, reel._grid(), 0.0)
        grid = reel._grid()
        left = indices[:, : grid.cols // 2 - 1]
        right = indices[:, grid.cols // 2 + 2:]
        self.assertEqual(int(left.max()), 0)
        self.assertEqual(int(right.min()), 255)

    def test_braille_dither_renders_without_broadcast_error(self):
        # Regression: jitter (rows, cols) was broadcast as (rows, cols, 1, 1)
        # against lum (rows, 4, cols, 2), raising ValueError for dither > 0.
        value = int(round(reel.BRAILLE_TONE_CUTOFF * 255)) + 2
        plain = self.indices((value, value, value))
        dithered = reel._braille_indices(
            Image.new("RGB", (reel.W, reel.H), (value, value, value)),
            1.0, 0.0, 0.0, reel._grid(), 1.0,
        )
        self.assertEqual(dithered.shape, plain.shape)
        self.assertFalse(np.array_equal(dithered, plain))


class DepthDefaultTests(unittest.TestCase):
    def test_depth_is_off_with_the_chosen_parallax_defaults(self):
        from look import DEFAULT_LOOK
        self.assertEqual(DEFAULT_LOOK.depth, "off")
        self.assertEqual(DEFAULT_LOOK.depth_strength, 0.25)
        self.assertEqual(DEFAULT_LOOK.depth_focus, 0.4)
        self.assertEqual(DEFAULT_LOOK.depth_defocus, 0.0)
