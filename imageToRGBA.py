"""Read the water colour from a photo of the black/white disk.

Returned dict (sent to the server as waterRgba):
  r, g, b  colour of the white half of the disk seen through the water, or of the
           water itself when it is too murky to see the disk.
  a        murkiness, 1 (clear) to 254 (disk invisible). It is how much of the disk's
           black/white contrast is gone, so fouling raises it too. 0 and 255 are
           never used: the dashboard reads them as a failed reading.
  status   "normal", "dark_water" (nearly black, e.g. storm runoff),
           "lighting_failure" (no LED light) or "overexposed" (solid white).
           The last two say nothing about the water, so r, g, b and a are left out.

The camera sees the rubber chamber wall around the disk. The wall is blue-grey, and
brighter than the disk in dirty water, so nothing outside the disk may be measured.
Only a central circle is used. It is inside the disk both under water and in air,
where the camera sees more of the wall.
The disk gets scratched and collects sediment; medians keep both from mattering much.
"""
import numpy as np
from PIL import Image

WORK_SIZE = 180         # photos are shrunk to this many pixels square
DISK_RADIUS = 0.30      # circle to measure, as a fraction of the photo's width
SEAM_MARGIN = 0.03      # ignore pixels this close to the black/white seam

# Linear light (0 to 1) from the white half below which dimness itself counts as murk.
# Above it only the black/white ratio matters, because the camera's gain is automatic.
DIM_WHITE = 0.35

DARK_LEVEL = 45         # 0-255; a photo whose brightest channel is below this is dark
NO_LIGHT_LEVEL = 2.0    # 0-255; mean green below this is a photo taken with no light
SHARP_EDGE = 0.8        # seam sharpness, relative to brightness, in a dark photo
WATER_GLOW = 1.6        # green/blue ratio; murky water absorbs blue, a dim grey photo does not
WHITE_OUT = 250         # 0-255; both halves above this in every channel is a blank photo


def _linear(rgb):
    """sRGB 0-255 to linear light 0-1."""
    c = np.asarray(rgb, dtype=float) / 255
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def _luminance(rgb):
    return float(np.dot(_linear(rgb), [0.2126, 0.7152, 0.0722]))


def splitHalves(pixels, x, y):
    """Masks of the (black, white) halves: the straight line that splits them best.

    A straight seam is used rather than a brightness threshold, so sediment on the
    white half stays in the white half and scratches on the black half stay black.
    """
    level = pixels.mean(axis=1)
    total, count = level.sum(), len(level)
    best, bestScore = None, -1.0

    for angle in np.arange(0, np.pi, np.pi / 36):
        distance = x * np.cos(angle) + y * np.sin(angle)
        for offset in np.arange(-0.5, 0.51, 0.1) * DISK_RADIUS * WORK_SIZE:
            side = distance > offset
            n = side.sum()
            if n < count * 0.2 or n > count * 0.8:
                continue
            here = level[side].sum()
            difference = here / n - (total - here) / (count - n)
            score = n * (count - n) * difference ** 2
            if score > bestScore:
                bestScore = score
                best = (distance - offset) * (1 if difference > 0 else -1)

    margin = SEAM_MARGIN * WORK_SIZE
    return best < -margin, best > margin


def _seamSharpness(image, mask):
    """Strongest brightness step in the disk, relative to how bright the photo is."""
    level = image.mean(axis=2)
    gradientY, gradientX = np.gradient(level)
    return float(np.percentile(np.hypot(gradientX, gradientY)[mask], 99) / (level[mask].mean() + 1))


def _hasWaterGlow(image, mask):
    """Is a dark photo lit by the LEDs through dirty water?

    Dirty water blurs the disk and scatters the LEDs into a faint green-brown glow.
    With no LEDs the photo is black or grey, or leaked daylight shows a crisp disk.
    """
    _, green, blue = image.mean(axis=(0, 1))
    return (green >= NO_LIGHT_LEVEL and green >= WATER_GLOW * blue
            and _seamSharpness(image, mask) <= SHARP_EDGE)


def analyse(photo):
    """The reading for a PIL image. See the top of this file."""
    photo = photo.convert("RGB").resize((WORK_SIZE, WORK_SIZE), Image.BOX)
    image = np.asarray(photo, dtype=float)

    rows, columns = np.mgrid[:WORK_SIZE, :WORK_SIZE]
    x, y = columns - (WORK_SIZE - 1) / 2, rows - (WORK_SIZE - 1) / 2
    mask = np.hypot(x, y) < DISK_RADIUS * WORK_SIZE
    pixels = image[mask]

    black, white = splitHalves(pixels, x[mask], y[mask])
    whiteColor = np.median(pixels[white], axis=0)
    blackColor = np.median(pixels[black], axis=0)

    status = "normal"
    if min(whiteColor.min(), blackColor.min()) > WHITE_OUT:
        return {"status": "overexposed"}
    if whiteColor.max() < DARK_LEVEL:
        if not _hasWaterGlow(image, mask):
            return {"status": "lighting_failure"}
        status = "dark_water"

    whiteLight, blackLight = _luminance(whiteColor), _luminance(blackColor)
    contrast = (whiteLight - blackLight) / max(whiteLight, DIM_WHITE)
    r, g, b = (int(round(c)) for c in whiteColor)
    a = int(np.clip(round(255 * (1 - contrast)), 1, 254))
    return {"r": r, "g": g, "b": b, "a": a, "status": status}


def getRgbaFromImage(waterPhotoPath):
    try:
        with Image.open(waterPhotoPath) as photo:
            return analyse(photo)
    except Exception as e:
        return {"error": f"Error processing image: {e}"}
