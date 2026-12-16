"""Water colour from a photo. Each drawn photo copies a failure seen in the field.
Needs numpy and Pillow. Run from the repo root: python3 -m unittest discover tests
"""
import importlib.util
import json
import os
import tempfile
import unittest

try:
    import numpy as np
    from PIL import Image, ImageFilter
except ImportError:
    raise unittest.SkipTest("numpy and Pillow are needed")

# Loaded by path because test_device.py puts a stand-in under the module's name.
_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "imageToRGBA.py")
_spec = importlib.util.spec_from_file_location("realImageToRGBA", _path)
imageToRGBA = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(imageToRGBA)

SIZE = 540
WALL = (160, 165, 175)
WHITE, BLACK = (200, 195, 180), (25, 35, 33)
rows, columns = np.mgrid[:SIZE, :SIZE]
x, y = columns - SIZE / 2, rows - SIZE / 2


def photo(white=WHITE, black=BLACK, wall=WALL, radius=0.42, angle=0.6, blur=0):
    image = np.empty((SIZE, SIZE, 3), np.uint8)
    image[:] = wall
    disk = np.hypot(x, y) < radius * SIZE
    side = x * np.cos(angle) + y * np.sin(angle) > 0
    image[disk & side] = white
    image[disk & ~side] = black
    if blur:
        image = np.array(Image.fromarray(image).filter(ImageFilter.GaussianBlur(blur)))
    return image


def read(image):
    return imageToRGBA.analyse(Image.fromarray(image))


class WaterColor(unittest.TestCase):
    def assertColor(self, reading, expected, within=6):
        for channel, value in zip("rgb", expected):
            self.assertAlmostEqual(reading[channel], value, delta=within, msg=str(reading))

    def test_clean_disk_at_any_rotation(self):
        for angle in np.arange(0, 6.2, 0.7):
            reading = read(photo(angle=angle))
            self.assertColor(reading, WHITE)
            self.assertEqual(reading["status"], "normal")
            self.assertLess(reading["a"], 30)

    def test_wall_is_never_the_water_color(self):
        # Once the disk is darker than the wall, the old code reported the wall.
        brown = (120, 105, 60)
        for black in ((60, 62, 40), brown):              # disk faint, then hidden
            self.assertColor(read(photo(white=brown, black=black)), brown)

    def test_framing_in_air_and_water(self):
        for radius in (0.36, 0.42, 0.6):
            self.assertColor(read(photo(radius=radius)), WHITE)

    def test_murkiness_rises_as_the_disk_fades(self):
        readings = [read(photo(white=w, black=b))["a"] for w, b in (
            (WHITE, BLACK), ((170, 155, 110), (50, 52, 40)), ((130, 115, 70), (80, 78, 50)),
            ((110, 100, 60), (110, 100, 60)))]
        self.assertEqual(readings, sorted(readings))
        self.assertGreater(readings[-1], 240)

    def test_scratches_and_sediment(self):
        image = photo(angle=0)
        rng = np.random.RandomState(1)
        for _ in range(40):                              # white scratches on the black half
            row, column = rng.randint(120, 420), rng.randint(90, 230)
            image[row:row + 4, column:column + 40] = (230, 230, 225)
        for _ in range(60):                              # brown specks on the white half
            row, column = rng.randint(120, 420), rng.randint(290, 430)
            image[row:row + 12, column:column + 12] = (90, 75, 40)
        reading, clean = read(image), read(photo(angle=0))
        self.assertColor(reading, WHITE, within=10)
        self.assertLess(abs(reading["a"] - clean["a"]), 15)

    def test_storm_water_is_a_reading(self):
        reading = read(photo(white=(34, 32, 5), black=(6, 14, 4), wall=(5, 14, 3), blur=45))
        self.assertEqual(reading["status"], "dark_water")
        self.assertGreater(reading["a"], 230)

    def test_no_led_light_is_not_a_reading(self):
        nothing = {"status": "lighting_failure"}
        self.assertEqual(read(np.zeros((SIZE, SIZE, 3), np.uint8)), nothing)
        self.assertEqual(read(np.full((SIZE, SIZE, 3), 32, np.uint8)), nothing)   # unit open
        daylight = photo(white=(12, 30, 10), black=(0, 1, 0), wall=(0, 1, 0))     # crisp disk
        self.assertEqual(read(daylight), nothing)

    def test_blank_white_photo(self):
        self.assertEqual(read(np.full((SIZE, SIZE, 3), 255, np.uint8)), {"status": "overexposed"})

    def test_alpha_avoids_the_dashboards_failure_values(self):
        for white, black in (((255, 255, 255), (0, 0, 0)), ((120, 110, 70), (120, 110, 70))):
            self.assertIn(read(photo(white=white, black=black))["a"], range(1, 255))

    def test_from_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "a.jpg")
            Image.fromarray(photo()).save(path)
            reading = imageToRGBA.getRgbaFromImage(path)
            # The dashboard reads str(dict) by swapping the quotes.
            self.assertEqual(json.loads(str(reading).replace("'", '"')), reading)
            with open(path, "wb") as f:
                f.write(b"not a photo")
            self.assertIn("error", imageToRGBA.getRgbaFromImage(path))
            self.assertIn("error", imageToRGBA.getRgbaFromImage(path + ".missing"))


if __name__ == "__main__":
    unittest.main()
