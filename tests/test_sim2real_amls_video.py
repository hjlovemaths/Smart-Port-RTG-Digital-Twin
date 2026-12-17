"""CPU-only checks for AMLS camera buffers and the four-camera MJPEG feed."""

from collections import deque
from concurrent.futures import Future
from io import BytesIO
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))

try:
    from pxr import UsdGeom  # noqa: F401
except ImportError:
    raise unittest.SkipTest('Requires the Kit USD Python environment')

from PIL import Image

from sim2real_amls_view import AmlsView, CORNERS, QUAD_FPS, SENSOR_RESOLUTION, _Lens, _mosaic, _tile, _tile_resolution
from sim2real_stream_view import _Capture


def camera_tile(rgb, rgba):
    # The top eight rows are black. Nonzero row padding must stay out of view.
    pixel = bytes(rgb if rgba else rgb[::-1]) + b'\x7f'
    padding = b'\xff' * 16
    pixels = (bytes(32 * 4) + padding) * 8 + (pixel * 32 + padding) * 24
    return _tile(pixels, 32, 32, 32 * 4 + len(padding), rgba)[0]


class AmlsVideo(unittest.TestCase):
    def test_switch_reuses_fixed_products_and_keeps_the_calibrated_sensor(self):
        job = ('landing', 'yard', 'pick', 40, 2, 'normal', 3, 1)
        with patch('sim2real_amls_view.AmlsScene'), patch('sim2real_amls_view.shorten_idle_rendering'), \
                patch('sim2real_amls_view.restore_idle_rendering'), patch('sim2real_amls_view._Lens') as make:
            make.side_effect = lambda *args, **kw: Mock(frames=0, resolution=SENSOR_RESOLUTION)
            view = AmlsView()
            view._settings = job
            view.select(*job, 'overview')
            single = view._peers[0]
            view.select(*job, 'quad')
            tiles = tuple(view._peers)
            self.assertEqual(len(tiles), 4)
            single.set_active.assert_called_with(False)
            view.select(*job, 'C3')
            self.assertEqual(view.resolution, SENSOR_RESOLUTION)
            for feed in tiles:
                feed.set_active.assert_called_with(False)
            view.select(*job, 'C5')
            self.assertIs(view._peers[0], single)
            single.set_active.assert_called_with(True)
            view.select(*job, 'quad')
            self.assertEqual(tuple(view._peers), tiles)
            self.assertEqual(make.call_count, 6)
            self.assertEqual({c.args[2] for c in make.call_args_list[1:]}, set(range(1, 6)))
            for feed in (single, *tiles):
                feed.close.assert_not_called()
            view.close()
            for feed in (view._sensor, single, *tiles):
                feed.close.assert_called_once()

    def test_paused_lens_retires_readbacks_without_releasing_texture(self):
        lens = _Lens.__new__(_Lens)
        lens.closed, lens.error = False, ''
        lens._texture = texture = Mock(updates_enabled=True)
        lens._sample = (1., b'old')
        old = _Capture(1.)
        lens._captures = deque([old])
        lens._readbacks = set()
        lens.set_active(False)
        self.assertFalse(texture.updates_enabled)
        self.assertIsNone(lens._sample)
        lens.set_active(True)
        self.assertIs(lens._texture, texture)
        self.assertTrue(texture.updates_enabled)
        lens._captured(old, None, 0, 0, 0, None)
        self.assertFalse(lens.error)
        self.assertFalse(lens._captures)

    def test_quad_cameras_start_on_one_clock(self):
        view = AmlsView.__new__(AmlsView)
        view.closed, view.error = False, ''
        view._datum = object()
        view._exercise, view._sensor = Mock(finished=False), Mock(error='')
        view._peers = [Mock(error='', _next_frame=0.) for _ in CORNERS]
        view._display, view._update_rig, view._infer = Mock(), Mock(), Mock()
        with patch('sim2real_amls_view.time.perf_counter', return_value=7.5):
            view.tick()
        for feed in view._peers:
            self.assertEqual(feed._next_frame, 7.5)
            feed.tick.assert_called_once_with(capture_time=7.5)
        self.assertGreaterEqual(QUAD_FPS, 25)

    def test_quad_never_resubmits_the_same_drawable(self):
        lens = _Lens.__new__(_Lens)
        lens._corner, lens._draws, lens._last_draw = 0, 7, 6
        with patch('sim2real_airs_view._CameraFeed._capture_due', return_value=True):
            self.assertTrue(lens._capture_due(1.))
            self.assertFalse(lens._capture_due(1.04))
            lens._draws += 1
            self.assertTrue(lens._capture_due(1.06))

    def test_quad_checks_lens_pixels_and_crops_only_overscan(self):
        self.assertEqual(len({_tile_resolution(i) for i in range(4)}), 4)
        for i, name in enumerate(CORNERS):
            width, height = _tile_resolution(i)
            margin = (width - 512) // 2
            for j, (x, y) in enumerate(((415, 79), (96, 79), (415, 208), (96, 208))):
                with self.subTest(expected=name, received=CORNERS[j]):
                    raw = Image.new('RGBA', (width, height), 'magenta')
                    image = Image.new('RGB', (512, 288), 'gray')
                    image.paste((185, 165, 20), (x-34, y-28, x+34, y+28))
                    raw.paste(image, (margin, 0))
                    tile, _ = _tile(raw.tobytes(), width, height, width*4, True, corner=i)
                    if i == j:
                        self.assertEqual(tile.size, image.size)
                        self.assertEqual(tile.tobytes(), image.tobytes())
                    else:
                        self.assertIsNone(tile)

    def test_quad_discards_wrong_size_before_unpack_and_dark_startup(self):
        width, height = _tile_resolution(1)
        self.assertIsNone(_tile(b'', width, height, width*4, True, corner=0)[0])
        dark = Image.new('RGBA', (width, height), (1, 1, 1))
        dark.paste((24, 24, 24, 255), (0, 0, 160, 160))
        self.assertIsNone(_tile(dark.tobytes(), width, height, width*4, True, corner=1)[0])

    def test_strided_rgbx_and_bgrx_ignore_padding_and_blank_frames(self):
        for rgba in (True, False):
            with self.subTest(rgba=rgba):
                self.assertIsNone(camera_tile((0, 0, 0), rgba))
                tile = camera_tile((235, 130, 17), rgba)
                self.assertEqual(tile.getpixel((31, 7)), (0, 0, 0))
                self.assertEqual(tile.getpixel((0, 8)), (235, 130, 17))
                self.assertEqual(tile.getpixel((31, 31)), (235, 130, 17))

    def test_quad_encodes_once_in_cab_left_order(self):
        colors = {'C4': (0, 255, 0), 'C5': (255, 0, 0), 'C6': (0, 0, 255), 'C7': (255, 255, 0)}
        with patch.object(Image.Image, 'save', autospec=True, side_effect=Image.Image.save) as save:
            jpeg = _mosaic([camera_tile(colors[name], True) for name in CORNERS])
            save.assert_called_once()
        with Image.open(BytesIO(jpeg)) as image:
            self.assertEqual((image.format, image.size), ('JPEG', (64, 64)))
            for i, name in enumerate(('C5', 'C4', 'C6', 'C7')):
                actual = image.getpixel((16 + 32 * (i % 2), 20 + 32 * (i // 2)))
                for a, b in zip(actual, colors[name]):
                    self.assertAlmostEqual(a, b, delta=3, msg=name)

    def test_reset_retires_pending_encodes_and_late_gpu_callbacks(self):
        lens = _Lens.__new__(_Lens)
        lens.closed, lens.error = False, ''
        old, encoding = _Capture(1.), _Capture(2., Future())
        lens._captures = deque([old, encoding])
        lens._sample, lens._next_frame = (1., b'old frame'), 3.
        lens._reset_feed('C4')
        self.assertFalse(lens._captures)
        self.assertEqual(lens._next_frame, 0.)
        self.assertTrue(lens._settling)
        # Even at identical clock ticks, a retired callback must exit before
        # attempting to interpret its renderer buffer.
        current = _Capture(old.started)
        lens._captures.append(current)
        encoding.encoded.set_result((b'old frame', 0.))
        lens._captured(old, None, 0, 0, 0, None)
        self.assertEqual(lens.error, '')
        self.assertEqual(list(lens._captures), [current])
        self.assertIsNone(current.encoded)
        self.assertIsNone(lens._sample)

    def test_only_repeats_shorten_warmup_and_clear_old_frames(self):
        lens = _Lens.__new__(_Lens)
        for camera, draws in (('C3', 6), ('C5', 4)):
            lens._captures = deque([_Capture(1.)])
            lens._draws, lens._sample = 15, (1., b'last pass')
            lens._reset_feed(camera, repeat=True)
            self.assertFalse(lens._captures)
            self.assertIsNone(lens._sample)
            self.assertTrue(lens._settling)
            self.assertEqual((lens._draws, lens._settle_draws), (0, 2))
            lens._reset_feed(camera)
            self.assertEqual(lens._settle_draws, draws)

    def test_late_readback_does_not_extend_measurement_lifetime(self):
        lens = _Lens.__new__(_Lens)
        lens._sample_started = 1.
        lens._sample = (1.7, b'jpeg')
        lens._settling = False
        self.assertEqual(lens.picture(1.75), b'jpeg')
        self.assertIsNone(lens.picture(1.9))

    def test_rate_counts_completed_mosaics_only(self):
        view = AmlsView.__new__(AmlsView)
        view._camera, view.resolution = 'quad', (1024, 576)
        view._peers = [Mock() for _ in CORNERS]
        view._peers[0].stats.return_value = {'capture_fps': 20.}
        view._exercise = Mock()
        view._rate_start = view._measured = None
        view._fps = view._source = view.frames = 0
        for index in range(11):
            view._publish(10. + index / 10, b'mosaic')
        self.assertEqual(view.stats()['capture_fps'], 10.)


if __name__ == '__main__':
    unittest.main()
