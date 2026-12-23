"""Steps that blur, sharpen, clean and bend a picture."""

import math

import cv2
import numpy as np
from PIL import Image

from ..engine.errors import SnapBeltError
from ..engine.settings import Field
from .base import StepType
from .colour import Recolour, amount, luma, shift
from .size import with_unit

MOST = 32766  # OpenCV cannot bend an image with a longer side than this


def length(key, label, default, low=0, **more):
    more.setdefault("help", "A percentage is of the photo's shorter side.")
    return Field(key, label, "length", default, low=low, **more)


def across_short(key, picture, values):
    return values.length(key, min(picture.width, picture.height), picture.dpi)


def soften(pixels, sigma):
    """A Gaussian blur. A large one works on a reduced copy, which looks the same and stays fast."""
    if sigma < 0.05:
        return pixels
    h, w = pixels.shape[:2]
    factor = max(1, int(sigma / 4))
    if factor == 1:
        return cv2.GaussianBlur(pixels, (0, 0), sigma, borderType=cv2.BORDER_REPLICATE)
    # Whole blocks only, or the result would move a little.
    room = -h % factor, -w % factor
    whole = cv2.copyMakeBorder(pixels, 0, room[0], 0, room[1], cv2.BORDER_REPLICATE) if any(room) else pixels
    size = whole.shape[1] // factor, whole.shape[0] // factor
    small = cv2.resize(whole, size, interpolation=cv2.INTER_AREA).astype(np.float32)
    small = cv2.GaussianBlur(small, (0, 0), sigma / factor, borderType=cv2.BORDER_REPLICATE)
    large = cv2.resize(small, (whole.shape[1], whole.shape[0]), interpolation=cv2.INTER_LINEAR)[:h, :w]
    return cv2.convertScaleAbs(large) if pixels.dtype == np.uint8 else large


def solid_colours(pixels):
    """Colours multiplied by their opacity, so hidden colours cannot leak when pixels mix."""
    return np.array(Image.fromarray(pixels).convert("RGBa")) if pixels.shape[2] == 4 else pixels


def plain_colours(pixels):
    """The opposite of solid_colours()."""
    if pixels.shape[2] == 3:
        return pixels
    h, w = pixels.shape[:2]
    raw = np.minimum(pixels, pixels[:, :, 3:]).tobytes()
    return np.array(Image.frombuffer("RGBa", (w, h), raw, "raw", "RGBa", 0, 1).convert("RGBA"))


class Effect(StepType):
    """An effect that mixes or moves pixels. work() gets colours multiplied by their opacity."""

    group, local = "Effects", True

    @classmethod
    def work(cls, pixels, values, picture):
        """New pixels. Never changes the ones given."""
        raise NotImplementedError

    @classmethod
    def apply(cls, picture, values):
        old = solid_colours(picture.pixels)
        new = cls.work(old, values, picture)
        return picture if new is old else picture.with_pixels(plain_colours(new))


class ColourEffect(Recolour):
    """An effect that changes colours and leaves opacity as it is."""

    group = "Effects"


def line_kernel(long, angle):
    """A line of this length, as weights for a motion blur."""
    a, half = math.radians(angle), (long - 1) / 2
    size = 2 * math.ceil(half) + 3
    kernel, middle = np.zeros((size, size), np.float32), size // 2
    for at in np.linspace(-half, half, 4 * math.ceil(long) + 1):
        x, y = middle + at * math.cos(a), middle + at * math.sin(a)
        col, row = int(x), int(y)
        for r, share in ((row, 1 - y + row), (row + 1, y - row)):
            kernel[r, col] += share * (1 - x + col)
            kernel[r, col + 1] += share * (x - col)
    return kernel / kernel.sum()


class Blur(Effect):
    kind, label = "blur", "Blur"
    memory = 25
    fields = (
        Field(
            "method",
            "Method",
            "choice",
            "even",
            (("even", "Even (Gaussian)"), ("motion", "Motion"), ("median", "Keep edges (median)")),
        ),
        length("radius", "Strength", "0.5 %", shown_if=("method", ("even", "median"))),
        length("long", "Length", "3 %", shown_if=("method", ("motion",))),
        amount("angle", "Angle", -180, 0, 180, shown_if=("method", ("motion",)), help="Degrees clockwise."),
    )

    @classmethod
    def summary(cls, settings):
        if settings["method"] == "motion":
            return f"Motion, {with_unit(settings['long'])}"
        return f"{'Median' if settings['method'] == 'median' else 'Even'}, {with_unit(settings['radius'])}"

    @classmethod
    def work(cls, pixels, values, picture):
        method = values["method"]
        if method == "motion":
            long = across_short("long", picture, values)
            if long <= 1:
                return pixels
            factor = max(1, math.ceil(long / 400))  # a very long blur works on a reduced copy
            kernel = line_kernel(long / factor, values.number("angle"))
            return cls.reduced(pixels, factor, lambda p: cv2.filter2D(p, -1, kernel, borderType=cv2.BORDER_REPLICATE))
        radius = across_short("radius", picture, values)
        if method == "even":
            return soften(pixels, radius)
        if radius < 0.5:
            return pixels
        factor = max(1, math.ceil(radius / 100))
        return cls.reduced(pixels, factor, lambda p: cv2.medianBlur(p, 2 * round(radius / factor) + 1))

    @staticmethod
    def reduced(pixels, factor, work):
        if factor == 1:
            return work(pixels)
        h, w = pixels.shape[:2]
        small = cv2.resize(pixels, (max(1, w // factor), max(1, h // factor)), interpolation=cv2.INTER_AREA)
        return cv2.resize(work(small), (w, h), interpolation=cv2.INTER_LINEAR)


class Sharpen(ColourEffect):
    kind, label = "sharpen", "Sharpen"
    memory = 40
    fields = (
        amount("amount", "Strength", 0, 80, 500),
        length("radius", "Size of detail", "1 px", low=0.1),
        amount("smooth", "Leave smooth areas", 0, 2, 50, help="Higher values keep skies and skin free of grain."),
    )

    @classmethod
    def summary(cls, settings):
        return f"Strength {settings['amount']}, detail {with_unit(settings['radius'])}"

    @classmethod
    def colours(cls, rgb, values, picture):
        strength, smooth = values.number("amount") / 100, values.number("smooth")
        if not strength:
            return rgb
        light = luma(rgb).astype(np.float32)
        detail = light - soften(light, across_short("radius", picture, values))
        # Only the light is sharpened, so edges get no coloured lines.
        size = np.abs(detail)
        kept = np.maximum(size - smooth, 0)
        by = np.sign(detail) * (kept if smooth else size) * strength
        return shift(rgb, np.rint(np.clip(by, -255, 255)).astype(np.int16))


class ReduceNoise(ColourEffect):
    kind, label = "reduce-noise", "Reduce noise"
    fields = (
        Field(
            "method",
            "Method",
            "choice",
            "fast",
            (("fast", "Fast"), ("best", "Best, but slow")),
            help="Best takes several seconds for each large photo.",
        ),
        amount("grain", "Grain", 0, 30),
        amount("colour", "Coloured spots", 0, 50),
    )

    @classmethod
    def summary(cls, settings):
        method = "Best" if settings["method"] == "best" else "Fast"
        return f"{method}, grain {settings['grain']}, colour {settings['colour']}"

    @classmethod
    def colours(cls, rgb, values, picture):
        # A reduced preview has less noise already.
        grain, spots = (values.number(k) * values.scale for k in ("grain", "colour"))
        if not grain and not spots:
            return rgb
        light, *tints = cv2.split(cv2.cvtColor(rgb, cv2.COLOR_RGB2YCrCb))
        if grain:
            if values["method"] == "best":
                light = cv2.fastNlMeansDenoising(light, None, grain * 0.3, 5, 13)
            else:
                light = cv2.bilateralFilter(light, 7, 2 + grain * 1.2, 2.5)
        if spots:
            h, w = rgb.shape[:2]
            small = max(1, w // 2), max(1, h // 2)  # spots of colour are large, so half the size is enough
            for number, tint in enumerate(tints):
                less = cv2.resize(tint, small, interpolation=cv2.INTER_AREA)
                less = cv2.bilateralFilter(less, 9, 2 + spots * 0.5, 4)
                tints[number] = cv2.resize(less, (w, h), interpolation=cv2.INTER_LINEAR)
        return cv2.cvtColor(cv2.merge([light, *tints]), cv2.COLOR_YCrCb2RGB)


class Mosaic(Effect):
    kind, label = "mosaic", "Mosaic"
    about = "To hide a face or a number, add a Select area step before this one."
    fields = (length("size", "Size of squares", "3 %", low=0.01),)

    @classmethod
    def summary(cls, settings):
        return f"{with_unit(settings['size'])} squares"

    @classmethod
    def work(cls, pixels, values, picture):
        size = across_short("size", picture, values)
        if size <= 1:
            return pixels
        out = np.empty_like(pixels)
        rows, cols = (np.unique(np.rint(np.arange(0, side, size)).astype(int)) for side in pixels.shape[:2])
        rows, cols = rows[rows < pixels.shape[0]], cols[cols < pixels.shape[1]]
        wide = np.diff(np.append(cols, pixels.shape[1]))
        for top, bottom in zip(rows, np.append(rows[1:], pixels.shape[0]), strict=True):
            line = pixels[top:bottom].sum(axis=0, dtype=np.uint32)
            mean = np.add.reduceat(line, cols, axis=0) / ((bottom - top) * wide[:, None])
            out[top:bottom] = np.repeat(np.rint(mean).astype(np.uint8), wide, axis=0)
        return out


class Distort(Effect):
    kind, label = "distort", "Distort"
    fields = (
        Field("method", "Method", "choice", "swirl", (("swirl", "Swirl"), ("fisheye", "Fish eye"))),
        amount("turn", "Turn", -720, 90, 720, shown_if=("method", ("swirl",)), help="Degrees clockwise."),
        amount("bulge", "Strength", -100, 60, shown_if=("method", ("fisheye",)), help="A negative value pinches."),
        length("size", "Width of the effect", "100 %", low=0.01),
        amount("x", "Centre from the left (%)", 0, 50),
        amount("y", "Centre from the top (%)", 0, 50),
    )

    @classmethod
    def summary(cls, settings):
        if settings["method"] == "swirl":
            return f"Swirl, {settings['turn']}°"
        return f"Fish eye, {settings['bulge']}"

    @classmethod
    def work(cls, pixels, values, picture):
        h, w = pixels.shape[:2]
        swirl = values["method"] == "swirl"
        power = values.number("turn" if swirl else "bulge")
        if not power:
            return pixels
        if max(w, h) > MOST:
            raise SnapBeltError(f"This works only up to {MOST:,} pixels on each side.")
        reach = max(across_short("size", picture, values) / 2, 0.5)
        middle = w * values.number("x") / 100 - 0.5, h * values.number("y") / 100 - 0.5
        left, right = (max(0, math.floor(middle[0] - reach)), min(w, math.ceil(middle[0] + reach) + 1))
        first, last = (max(0, math.floor(middle[1] - reach)), min(h, math.ceil(middle[1] + reach) + 1))
        out, dx = pixels.copy(), np.arange(left, right, dtype=np.float32) - middle[0]
        strength = power * (0.008 if power > 0 else 0.005)
        for top in range(first, last, 256):
            dy = (np.arange(top, min(top + 256, last), dtype=np.float32) - middle[1])[:, None]
            far = np.minimum(np.sqrt(dx * dx + dy * dy) / reach, 1)
            if swirl:
                turn = -math.radians(power) * (1 - far) ** 2
                sin, cos = np.sin(turn), np.cos(turn)
                x, y = dx * cos - dy * sin, dx * sin + dy * cos
            else:
                closer = 1 - strength * (1 - far * far)
                x, y = dx * closer, dy * closer
            x, y = (x + middle[0]).astype(np.float32), (y + middle[1]).astype(np.float32)
            out[top : top + len(dy), left:right] = cv2.remap(
                pixels, x, y, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE
            )
        return out


class Anaglyph(ColourEffect):
    kind, label = "anaglyph", "Anaglyph"
    about = "For red and cyan 3D glasses. The red glass is on the left eye."
    fields = (
        Field("depth", "Depth", "length", "1 %", help="A percentage is of the photo's width."),
        Field(
            "look",
            "Colours",
            "choice",
            "calm",
            (("full", "Full"), ("calm", "Calm, easier on the eyes"), ("grey", "Grey")),
        ),
    )

    @classmethod
    def summary(cls, settings):
        return f"Depth {with_unit(settings['depth'])}"

    @classmethod
    def colours(cls, rgb, values, picture):
        half, look = values.length("depth", picture.width, picture.dpi) / 2, values["look"]
        size = picture.width, picture.height

        def moved(pixels, by):
            matrix = np.array([[1.0, 0, by], [0, 1.0, 0]])
            return cv2.warpAffine(pixels, matrix, size, borderMode=cv2.BORDER_REPLICATE)

        grey = None if look == "full" else luma(rgb)
        left = moved(rgb[:, :, 0].copy() if look == "full" else grey, half)
        right = moved(grey if look == "grey" else rgb, -half)
        parts = (right, right) if look == "grey" else (right[:, :, 1], right[:, :, 2])
        return np.dstack([left, *parts])


class Thicken(Effect):
    kind, label = "thicken", "Thicken or thin"
    fields = (
        Field(
            "grow",
            "Grow",
            "choice",
            "dark",
            (("dark", "Dark parts, such as thin text"), ("light", "Light parts")),
        ),
        length("radius", "By", "1 px"),
    )

    @classmethod
    def summary(cls, settings):
        return f"{'Dark' if settings['grow'] == 'dark' else 'Light'} parts by {with_unit(settings['radius'])}"

    @classmethod
    def work(cls, pixels, values, picture):
        radius = across_short("radius", picture, values)
        if radius <= 0:
            return pixels
        if radius > 200:
            raise SnapBeltError("By: This works only up to 200 pixels.")
        whole = math.ceil(radius)
        near = np.arange(-whole, whole + 1)
        shape = (near * near + (near * near)[:, None] <= (radius + 0.3) ** 2).astype(np.uint8)
        work = cv2.dilate if values["grow"] == "light" else cv2.erode
        new = work(pixels[:, :, :3], shape) if pixels.shape[2] == 4 else work(pixels, shape)
        part = radius % 1
        if radius < 1:  # part of a pixel: blend
            new = cv2.addWeighted(new, part, pixels[:, :, :3], 1 - part, 0)
        return np.dstack([new, pixels[:, :, 3]]) if pixels.shape[2] == 4 else new


class NormalMap(ColourEffect):
    kind, label = "normal-map", "Normal map"
    memory = 65
    about = "Turns light and dark into slopes, for use in 3D programs and games."
    fields = (
        amount("strength", "Strength", 0, 20),
        length("smooth", "Smooth first", "0 px"),
        Field(
            "up",
            "Green points",
            "choice",
            "up",
            (("up", "Up (OpenGL, Blender, Unity)"), ("down", "Down (DirectX, Unreal)")),
        ),
    )

    @classmethod
    def summary(cls, settings):
        return f"Strength {settings['strength']}, green {settings['up']}"

    @classmethod
    def colours(cls, rgb, values, picture):
        high = soften(luma(rgb).astype(np.float32) / 255, across_short("smooth", picture, values))
        slope = values.number("strength") * values.scale / 8 * 0.4
        x = cv2.Sobel(high, cv2.CV_32F, 1, 0, scale=-slope, borderType=cv2.BORDER_REPLICATE)
        y = cv2.Sobel(high, cv2.CV_32F, 0, 1, scale=slope, borderType=cv2.BORDER_REPLICATE)
        if values["up"] == "down":
            y = -y
        long = np.sqrt(x * x + y * y + 1)
        return np.rint(np.dstack([x / long, y / long, 1 / long]) * 127.5 + 127.5).astype(np.uint8)


class RedEye(ColourEffect):
    kind, label = "red-eye", "Red-eye removal"
    fields = (
        Field(
            "where",
            "Look at",
            "choice",
            "eyes",
            (("eyes", "Eyes that SnapBelt finds"), ("all", "Everything selected")),
            help="If an eye is missed, add a Select area step over it and choose Everything selected.",
        ),
        amount("reach", "How much red", 0, 50, help="Higher values also change paler reds."),
        amount("dark", "Darken", 0, 40),
    )

    @classmethod
    def summary(cls, settings):
        return "Eyes that SnapBelt finds" if settings["where"] == "eyes" else "Everything selected"

    @staticmethod
    def find_eyes(rgb):
        """Where eyes are, as (left, top, width, height). It uses a detector that comes with OpenCV."""
        scale = min(1, 1600 / max(rgb.shape[:2]))
        grey = cv2.equalizeHist(cv2.resize(luma(rgb), None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA))
        faces, eyes = (
            cv2.CascadeClassifier(cv2.data.haarcascades + f"haarcascade_{name}.xml")
            for name in ("frontalface_alt2", "eye")
        )
        if faces.empty() or eyes.empty():
            raise SnapBeltError("The part that finds eyes is missing from this copy of SnapBelt.")
        found = []
        for x, y, w, h in faces.detectMultiScale(grey, 1.1, 4, minSize=(40, 40)):
            upper = grey[y + h // 6 : y + h * 3 // 5, x : x + w]
            least = max(8, w // 8)
            for ex, ey, ew, eh in eyes.detectMultiScale(upper, 1.05, 3, minSize=(least, least)):
                found.append(tuple(v / scale for v in (x + ex, y + h // 6 + ey, ew, eh)))
        return found

    @staticmethod
    def red_parts(rgb, reach):
        """How much of each pixel is flash red, from 0 to 1."""
        r, g, b = cv2.split(rgb.astype(np.float32))
        other = np.maximum(g, b)
        limit = 2.2 - reach / 100 * 1.1
        red = ((r > 50) & (r > other * limit)).astype(np.uint8)
        if not red.any():
            return None
        size = max(3, round(math.sqrt(cv2.countNonZero(red)) / 8) | 1)
        round_shape = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))
        return cv2.GaussianBlur(cv2.dilate(red, round_shape).astype(np.float32), (0, 0), size / 4)

    @classmethod
    def colours(cls, rgb, values, picture):
        reach, dark = values.number("reach"), 1 - values.number("dark") / 100
        h, w = rgb.shape[:2]
        if values["where"] == "all":
            boxes = [cv2.boundingRect(picture.mask) if picture.selected else (0, 0, w, h)]
        else:
            boxes = cls.find_eyes(rgb)
        out = rgb
        for x, y, wide, high in boxes:
            left, top = max(0, math.floor(x)), max(0, math.floor(y))
            old = out[top : math.ceil(y + high), left : math.ceil(x + wide)]
            share = cls.red_parts(old, reach) if old.size else None
            if share is None:
                continue
            if out is rgb:
                out = rgb.copy()
            red = np.clip(share, 0, 1)[:, :, None]
            grey = old[:, :, 1:].mean(axis=2, keepdims=True, dtype=np.float32)
            # Bright spots in the eye stay bright.
            grey = grey * np.where(grey > 150, 1, dark)
            out[top : top + old.shape[0], left : left + old.shape[1]] = np.rint(old * (1 - red) + grey * red)
        return out


class ScanCleanUp(ColourEffect):
    kind, label = "scan-clean-up", "Scan clean-up"
    memory = 60
    fields = (
        Field(
            "do",
            "Remove",
            "choice",
            "dots",
            (("dots", "Dots of a printed photo"), ("lines", "Lines of old video")),
        ),
        amount("strength", "Strength", 0, 50, shown_if=("do", ("dots",))),
        Field(
            "keep",
            "Keep",
            "choice",
            "even",
            (("even", "First, third, fifth line"), ("odd", "Second, fourth, sixth line")),
            shown_if=("do", ("lines",)),
            help="Try the other one if movement still looks torn.",
        ),
    )

    @classmethod
    def summary(cls, settings):
        return f"Dots, strength {settings['strength']}" if settings["do"] == "dots" else "Lines of old video"

    @classmethod
    def colours(cls, rgb, values, picture):
        if values["do"] == "lines":
            h, first = len(rgb), 1 if values["keep"] == "odd" else 0
            if values.scale < 1 or h < 3:
                return rgb  # single lines are too fine to see in a reduced preview
            kept = np.arange(first, h, 2)
            lost = np.arange(1 - first, h, 2)
            above, below = np.clip(lost - 1, kept[0], kept[-1]), np.clip(lost + 1, kept[0], kept[-1])
            out = rgb.copy()
            out[lost] = (rgb[above].astype(np.uint16) + rgb[below] + 1) // 2
            return out
        strength = values.number("strength")
        if not strength:
            return rgb
        return np.dstack([cls.descreen(rgb[:, :, c], strength, values.scale) for c in range(3)])

    @staticmethod
    def descreen(one, strength, scale):
        """Print dots repeat evenly, so they are sharp peaks in the frequencies. Those are taken out."""
        h, w = one.shape
        room = cv2.getOptimalDFTSize(h + 32) - h, cv2.getOptimalDFTSize(w + 32) - w
        whole = cv2.copyMakeBorder(one, 0, room[0], 0, room[1], cv2.BORDER_REFLECT_101 if min(h, w) > 1 else 1)
        waves = cv2.dft(whole.astype(np.float32), flags=cv2.DFT_COMPLEX_OUTPUT)
        size = np.log1p(cv2.magnitude(waves[:, :, 0], waves[:, :, 1]))
        # The picture's own edges make long streaks. A dot stands out along its row and column too.
        usual = cv2.blur(size, (41, 41), borderType=cv2.BORDER_REFLECT)
        for line in ((41, 1), (1, 41)):
            usual = np.maximum(usual, cv2.blur(size, line, borderType=cv2.BORDER_REFLECT))
        y, x = np.fft.fftfreq(whole.shape[0])[:, None], np.fft.fftfreq(whole.shape[1])
        far = np.sqrt(x * x + y * y).astype(np.float32)
        peaks = (size > usual + 3.2 - strength / 100 * 1.6) & (far > min(0.05 / scale, 0.3))
        peaks &= size > math.log1p(whole.size * 0.02)  # too faint to see
        peaks = peaks.astype(np.uint8)
        if not peaks.any():
            return one
        less = cv2.GaussianBlur(cv2.dilate(peaks, np.ones((7, 7), np.uint8)).astype(np.float32), (0, 0), 1.5)
        waves *= (1 - np.clip(less * 1.2, 0, 1))[:, :, None]
        new = cv2.idft(waves, flags=cv2.DFT_REAL_OUTPUT | cv2.DFT_SCALE)[:h, :w]
        new = cv2.GaussianBlur(new, (0, 0), max(0.05, strength / 100 * scale))
        return np.rint(np.clip(new, 0, 255)).astype(np.uint8)


EFFECT_STEPS = (
    Blur, Sharpen, ReduceNoise, Mosaic, Distort, Anaglyph, Thicken, NormalMap, RedEye, ScanCleanUp,
)  # fmt: skip
