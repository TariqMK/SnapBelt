"""Steps that change colour. Each one leaves transparent areas as they are, unless it says otherwise."""

import math
from dataclasses import replace

import cv2
import numpy as np

from ..engine.curves import STRAIGHT, curve_table
from ..engine.settings import Field
from ..engine.web import quantize
from .base import StepType

LUMA = np.array([0.2126, 0.7152, 0.0722])
LEVELS = np.arange(256) / 255


def to_linear(value):
    """From the numbers in a file to amounts of light, both 0 to 1."""
    value = np.asarray(value, float)
    return np.where(value <= 0.04045, value / 12.92, ((value + 0.055) / 1.055) ** 2.4)


def from_linear(value):
    value = np.clip(value, 0, 1)
    return np.where(value <= 0.0031308, value * 12.92, 1.055 * value ** (1 / 2.4) - 0.055)


def luma(rgb):
    return cv2.transform(rgb, LUMA[None])


def table(*levels):
    """One table for all channels, or one each. Values are 0 to 1."""
    return np.stack([np.clip(v * 255 + 0.5, 0, 255).astype(np.uint8) for v in levels], axis=-1)


def look_up(rgb, lut):
    return cv2.LUT(rgb, lut[None] if lut.shape[1] == 3 else lut[:, 0])


def shift(rgb, by):
    """Add the same amount to red, green and blue. This changes the light but not the colour."""
    out = np.empty_like(rgb)
    for y in range(0, len(rgb), 256):
        out[y : y + 256] = np.clip(rgb[y : y + 256].astype(np.int16) + by[y : y + 256, :, None], 0, 255)
    return out


def sample(picture):
    """A spread of visible pixels, enough to judge the whole picture by."""
    gap = math.ceil(math.sqrt(picture.width * picture.height / 250_000))
    some = picture.pixels[::gap, ::gap].reshape(-1, picture.pixels.shape[2])
    if picture.selected:  # judge only what will change, unless that is next to nothing
        chosen = some[picture.mask[::gap, ::gap].reshape(-1) > 127]
        some = chosen if len(chosen) >= 100 else some
    if picture.has_alpha:
        some = some[some[:, 3] > 127]
    return some[:, :3] if len(some) else np.array([[0, 0, 0], [255, 255, 255]], np.uint8)


def signed(value):
    return f"+{value}" if isinstance(value, (int, float)) and value > 0 else str(value)


def words(settings, fields):
    """The settings that do something, such as "Brightness +10, contrast -5"."""
    parts = [f"{f.label.lower()} {signed(settings[f.key])}" for f in fields if settings[f.key] != f.default]
    text = ", ".join(parts)
    return text[:1].upper() + text[1:] or "No change yet"


def amount(key, label, low=-100, default=0, high=100, **more):
    return Field(key, label, "number", default, low=low, high=high, **more)


class Recolour(StepType):
    group, local = "Colour", True

    @classmethod
    def summary(cls, settings):
        return words(settings, [f for f in cls.fields if f.kind == "number" and f.used(settings)])

    @classmethod
    def colours(cls, rgb, values, picture):
        """New colours for these. Never changes the ones given."""
        raise NotImplementedError

    @classmethod
    def apply(cls, picture, values):
        old = np.ascontiguousarray(picture.pixels[:, :, :3])
        new = cls.colours(old, values, picture)
        if new is old:
            return picture
        return picture.with_pixels(np.dstack([new, picture.pixels[:, :, 3]]) if picture.has_alpha else new)


class Brightness(Recolour):
    kind, label = "brightness", "Brightness and contrast"
    fields = (amount("brightness", "Brightness"), amount("contrast", "Contrast"))

    @classmethod
    def colours(cls, rgb, values, picture):
        light, contrast = values.number("brightness"), values.number("contrast")
        if not light and not contrast:
            return rgb
        slope = math.tan((min(contrast, 99.5) / 100 + 1) * math.pi / 4)
        return look_up(rgb, table((LEVELS - 0.5) * slope + 0.5 + light / 200))


class Exposure(Recolour):
    kind, label = "exposure", "Exposure"
    fields = (
        amount("exposure", "Exposure", -5, 0, 5, help="In stops, as on a camera. 1 is twice as much light."),
        amount("midtones", "Midtones", 0.2, 1, 5, help="Above 1 is lighter. Black and white stay as they are."),
    )

    @classmethod
    def colours(cls, rgb, values, picture):
        stops, middle = values.number("exposure"), values.number("midtones")
        if not stops and middle == 1:
            return rgb
        return look_up(rgb, table(from_linear(to_linear(LEVELS) * 2**stops) ** (1 / middle)))


class Hue(Recolour):
    kind, label = "hue", "Hue and saturation"
    fields = (amount("hue", "Hue", -180, 0, 180), amount("saturation", "Saturation"), amount("lightness", "Lightness"))

    @classmethod
    def colours(cls, rgb, values, picture):
        hue, light = math.radians(values.number("hue")), values.number("lightness") / 100
        strength = values.number("saturation") / 100
        if not hue and not light and not strength:
            return rgb
        grey = np.tile(LUMA, (3, 1))
        cos, sin = math.cos(hue), math.sin(hue)
        turn = np.array([[-0.2126, -0.7152, 0.9278], [0.143, 0.140, -0.283], [-0.7874, 0.7152, 0.0722]])
        matrix = grey + cos * (np.eye(3) - grey) + sin * turn
        matrix = grey + (1 + strength * (2 if strength > 0 else 1)) * (matrix - grey)
        if hue or strength:
            rgb = cv2.transform(rgb, matrix)
        if light:
            rgb = look_up(rgb, table(LEVELS + (light * (1 - LEVELS) if light > 0 else light * LEVELS)))
        return rgb


class Balance(Recolour):
    kind, label = "colour-balance", "Colour balance"
    fields = (
        Field(
            "tones",
            "Change",
            "choice",
            "all",
            (("all", "All tones"), ("shadows", "Shadows"), ("midtones", "Midtones"), ("highlights", "Highlights")),
        ),
        amount("red", "Red", help="Below 0 adds cyan."),
        amount("green", "Green", help="Below 0 adds magenta."),
        amount("blue", "Blue", help="Below 0 adds yellow."),
        Field("keep", "Keep the brightness", "switch", True),
    )
    TONES = {
        "all": np.ones(256),
        "shadows": (1 - LEVELS) ** 2,
        "midtones": 4 * LEVELS * (1 - LEVELS),
        "highlights": LEVELS**2,
    }

    @classmethod
    def colours(cls, rgb, values, picture):
        by = [values.number(c) / 300 for c in ("red", "green", "blue")]
        if not any(by):
            return rgb
        new = look_up(rgb, table(*(LEVELS + b * cls.TONES[values["tones"]] for b in by)))
        return shift(new, luma(rgb).astype(np.int16) - luma(new)) if values["keep"] else new


def gains(rgb, amounts):
    """Multiply the light in each channel, without making the picture lighter or darker."""
    amounts = np.asarray(amounts, float)
    return look_up(rgb, table(*(from_linear(to_linear(LEVELS) * a) for a in amounts / (amounts @ LUMA))))


class Temperature(Recolour):
    kind, label = "temperature", "Temperature"
    fields = (
        amount("warmth", "Warmth", help="Below 0 is cooler and bluer."),
        amount("tint", "Tint", help="Below 0 is greener. Above 0 is more pink."),
    )

    @classmethod
    def colours(cls, rgb, values, picture):
        warm, tint = values.number("warmth") / 100, values.number("tint") / 100
        return gains(rgb, (2 ** (warm * 0.6), 2 ** (-tint * 0.5), 2 ** (-warm * 0.9))) if warm or tint else rgb


class WhiteBalance(Recolour):
    kind, label = "white-balance", "White balance"
    fields = (
        Field(
            "method",
            "Correct by",
            "choice",
            "average",
            (
                ("average", "Making the average grey"),
                ("white", "Making the brightest white"),
                ("pick", "A grey you set"),
            ),
        ),
        Field(
            "grey",
            "Should be grey",
            "colour",
            "#b4aa96",
            shown_if=("method", ("pick",)),
            help="The colour that a grey or white thing has in the photos now.",
        ),
        amount("strength", "Strength", 0, 100),
    )

    @classmethod
    def summary(cls, settings):
        way = {"average": "Average is grey", "white": "Brightest is white", "pick": "By a grey you set"}
        return f"{way.get(settings['method'], '')}, {settings['strength']} %"

    @classmethod
    def colours(cls, rgb, values, picture):
        if values["method"] == "pick":
            now = to_linear(np.array(values.colour("grey")[:3]) / 255)
        else:
            some = to_linear(sample(picture) / 255)
            if values["method"] == "white":
                now = np.percentile(some, 99, axis=0)
            else:
                clear = some[(some.max(axis=1) < 0.95) & (some.max(axis=1) > 0.002)]  # not burnt out, not black
                now = (clear if len(clear) > 100 else some).mean(axis=0)
        change = np.clip(now.max() / np.maximum(now, 1e-4), 1, 5) ** (values.number("strength") / 100)
        return rgb if np.ptp(change) < 0.005 else gains(rgb, change)


class Enhance(Recolour):
    kind, label = "auto-enhance", "Auto enhance"
    fields = (
        Field(
            "method",
            "Improve",
            "choice",
            "contrast",
            (
                ("contrast", "Contrast"),
                ("colour", "Contrast and colour cast"),
                ("even", "Spread the tones evenly"),
                ("local", "Detail in dark and light areas"),
            ),
        ),
        amount("strength", "Strength", 0, 100),
    )

    @classmethod
    def summary(cls, settings):
        way = {"contrast": "Contrast", "colour": "Contrast and colour", "even": "Even tones", "local": "Detail"}
        return f"{way.get(settings['method'], '')}, {settings['strength']} %"

    @classmethod
    def colours(cls, rgb, values, picture):
        method, strength = values["method"], values.number("strength") / 100
        if not strength:
            return rgb
        if method == "local":
            lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB)
            lab[:, :, 0] = cv2.createCLAHE(2.0, (8, 8)).apply(lab[:, :, 0])
            new = cv2.cvtColor(lab, cv2.COLOR_LAB2RGB)
        elif method == "even":
            counts = np.bincount(luma(sample(picture)[None])[0].ravel(), minlength=256)
            share = np.cumsum(counts) / counts.sum()
            old = luma(rgb)
            new = shift(rgb, np.clip(share * 255 + 0.5, 0, 255).astype(np.int16)[old] - old)
        else:
            some = sample(picture)
            parts = some.T if method == "colour" else [luma(some[None])[0].ravel()]
            levels = []
            for part in parts:
                low, high = np.percentile(part, (0.5, 99.5)) / 255
                levels.append((LEVELS - low) / (high - low) if high - low > 0.02 else LEVELS)
            new = look_up(rgb, table(*levels))
        return cv2.addWeighted(new, strength, rgb, 1 - strength, 0) if strength < 1 else new


class Curves(Recolour):
    kind, label = "curves", "Curves"
    fields = (
        Field(
            "channel",
            "Change",
            "choice",
            "all",
            (("all", "All colours"), ("red", "Red"), ("green", "Green"), ("blue", "Blue")),
        ),
        Field("curve", "Curve", "curve", STRAIGHT, help="Dark tones are on the left. Up is lighter."),
    )

    @classmethod
    def summary(cls, settings):
        points = settings["curve"]
        count = len(points) if isinstance(points, (list, tuple)) else 0
        return f"{dict(cls.fields[0].choices).get(settings['channel'], '')}, {count} points"

    @classmethod
    def colours(cls, rgb, values, picture):
        curve = curve_table(values["curve"]) / 255
        if np.allclose(curve, LEVELS):
            return rgb
        if values["channel"] == "all":
            return look_up(rgb, table(curve))
        return look_up(rgb, table(*(curve if c == values["channel"] else LEVELS for c in ("red", "green", "blue"))))


class Greyscale(Recolour):
    kind, label = "greyscale", "Greyscale"
    fields = (
        Field(
            "mix",
            "Based on",
            "choice",
            "eye",
            (
                ("eye", "How bright colours look"),
                ("equal", "All colours equally"),
                ("red", "Red, for dark skies"),
                ("green", "Green, for light leaves"),
                ("blue", "Blue, for hazy views"),
            ),
        ),
        amount("strength", "Strength", 0, 100),
    )
    MIXES = {"eye": LUMA, "equal": np.ones(3) / 3, "red": np.eye(3)[0], "green": np.eye(3)[1], "blue": np.eye(3)[2]}

    @classmethod
    def summary(cls, settings):
        return dict(cls.fields[0].choices).get(settings["mix"], "").split(",")[0]

    @classmethod
    def colours(cls, rgb, values, picture):
        strength = values.number("strength") / 100
        mix = np.tile(cls.MIXES[values["mix"]], (3, 1))
        return cv2.transform(rgb, strength * mix + (1 - strength) * np.eye(3)) if strength else rgb


class Sepia(Recolour):
    kind, label = "sepia", "Sepia"
    fields = (amount("strength", "Strength", 0, 100),)
    MATRIX = np.array([[0.393, 0.769, 0.189], [0.349, 0.686, 0.168], [0.272, 0.534, 0.131]])

    @classmethod
    def summary(cls, settings):
        return f"Strength {settings['strength']} %"

    @classmethod
    def colours(cls, rgb, values, picture):
        strength = values.number("strength") / 100
        return cv2.transform(rgb, strength * cls.MATRIX + (1 - strength) * np.eye(3)) if strength else rgb


class Invert(Recolour):
    kind, label = "invert", "Invert"
    about = "Turns each colour into its opposite, like a film negative."

    @classmethod
    def summary(cls, settings):
        return "Opposite colours"

    @classmethod
    def colours(cls, rgb, values, picture):
        return 255 - rgb


class Threshold(Recolour):
    kind, label = "threshold", "Threshold"
    fields = (
        Field(
            "method",
            "White starts at",
            "choice",
            "auto",
            (
                ("auto", "A level found for each photo"),
                ("area", "A level found for each area"),
                ("set", "A level you set"),
            ),
            help="Each area works best for a photographed page with uneven light.",
        ),
        amount("level", "Level", 0, 128, 255, shown_if=("method", ("set",))),
    )

    @classmethod
    def summary(cls, settings):
        way = {"auto": "Automatic", "area": "Automatic for each area"}
        return way.get(settings["method"], f"Level {settings['level']}")

    @classmethod
    def colours(cls, rgb, values, picture):
        light = luma(rgb)
        if values["method"] == "area":
            block = max(3, min(light.shape) // 16) | 1
            light = cv2.adaptiveThreshold(light, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY, block, 12)
        else:
            if values["method"] == "set":
                level = values.number("level")
            else:
                level = cv2.threshold(luma(sample(picture)[None]), 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)[0] + 1
            light = np.where(light >= level, np.uint8(255), np.uint8(0))
        return cv2.merge([light] * 3)


class ReplaceColour(StepType):
    kind, label, group = "replace-colour", "Replace colour", "Colour"
    local = True
    fields = (
        Field("old", "Replace", "colour", "#ffffff"),
        Field("new", "With", "colour", "transparent"),
        amount("tolerance", "How close", 0, 10, help="0 is only this exact colour. 100 is every colour."),
        amount("soft", "Soft edge", 0, 5),
        Field(
            "keep",
            "Keep light and shade",
            "switch",
            False,
            help="Moves similar colours by the same amount, so folds and shadows stay visible.",
        ),
    )

    @classmethod
    def summary(cls, settings):
        return f"{settings['old']} to {settings['new']}"

    @classmethod
    def predict(cls, shape, values):
        return replace(shape, has_alpha=shape.has_alpha or values.colour("new")[3] < 255)

    @classmethod
    def apply(cls, picture, values):
        old, new = (np.array(values.colour(k), np.float32) for k in ("old", "new"))
        reach, soft = values.number("tolerance"), max(values.number("soft"), 0.01)
        clear = new[3] == 0
        alpha = picture.has_alpha or new[3] < 255
        out = np.empty((picture.height, picture.width, 4 if alpha else 3), np.uint8)
        for y in range(0, picture.height, 256):
            part = picture.pixels[y : y + 256].astype(np.float32)
            rgb = part[:, :, :3]
            away = rgb - old[:3]
            far = np.sqrt((away * away).sum(axis=2, keepdims=True)) / 4.4167  # 100 is from black to white
            share = np.clip((reach + soft - far) / soft, 0, 1)
            done = out[y : y + 256]
            by = 0 if clear else (new[:3] - (old[:3] if values["keep"] else rgb)) * share
            done[:, :, :3] = np.clip(rgb + by + 0.5, 0, 255)
            if alpha:
                solid = part[:, :, 3:] if picture.has_alpha else 255
                done[:, :, 3:] = solid * (1 - share + share * new[3] / 255) + 0.5
        return picture.with_pixels(out)


class ReduceColours(StepType):
    kind, label, group = "reduce-colours", "Reduce colours", "Colour"
    local = True
    fields = (
        Field("colours", "Colours", "number", 16, low=2, high=256),
        Field("dither", "Blend with dots", "switch", True, help="Mixes dots of the colours, so skies look smoother."),
    )

    @classmethod
    def summary(cls, settings):
        return f"{settings['colours']} colours"

    @classmethod
    def apply(cls, picture, values):
        image = quantize(picture.pixels, round(values.number("colours")), dither=values["dither"])
        new = np.array(image.convert("RGBA").convert("RGB"))
        return picture.with_pixels(np.dstack([new, picture.pixels[:, :, 3]]) if picture.has_alpha else new)


class GradientMap(Recolour):
    kind, label = "gradient-map", "Gradient map"
    fields = (
        Field("dark", "Dark tones", "colour", "#1b2a49"),
        Field("three", "Set the midtones", "switch", False),
        Field("middle", "Midtones", "colour", "#c8553d", shown_if=("three", (True,))),
        Field("light", "Light tones", "colour", "#fff3e0"),
        amount("strength", "Strength", 0, 100),
    )

    @classmethod
    def summary(cls, settings):
        middle = f", {settings['middle']}" if settings["three"] else ""
        return f"{settings['dark']}{middle}, {settings['light']}"

    @classmethod
    def colours(cls, rgb, values, picture):
        strength = values.number("strength") / 100
        stops = [values.colour(k)[:3] for k in (("dark", "middle", "light") if values["three"] else ("dark", "light"))]
        at = np.linspace(0, 1, len(stops))
        lut = table(*(np.interp(LEVELS, at, [s[c] / 255 for s in stops]) for c in range(3)))
        new = lut[luma(rgb)]
        return cv2.addWeighted(new, strength, rgb, 1 - strength, 0) if strength < 1 else new


class Channels(StepType):
    kind, label, group = "channels", "Channels", "Colour"
    local = True
    fields = (
        Field(
            "do",
            "What to do",
            "choice",
            "swap",
            (("swap", "Swap channels"), ("extract", "Show one as grey"), ("shift", "Move one sideways")),
        ),
        Field(
            "order",
            "Swap",
            "choice",
            "bgr",
            (
                ("bgr", "Red and blue"),
                ("grb", "Red and green"),
                ("rbg", "Green and blue"),
                ("gbr", "All, one way round"),
                ("brg", "All, the other way"),
            ),
            shown_if=("do", ("swap",)),
        ),
        Field(
            "show",
            "Show",
            "choice",
            "red",
            (
                ("red", "Red"),
                ("green", "Green"),
                ("blue", "Blue"),
                ("hue", "Hue"),
                ("saturation", "Saturation"),
                ("brightness", "Brightness"),
                ("opacity", "Opacity"),
            ),
            shown_if=("do", ("extract",)),
        ),
        Field(
            "channel",
            "Channel",
            "choice",
            "red",
            (("red", "Red"), ("green", "Green"), ("blue", "Blue")),
            shown_if=("do", ("shift",)),
        ),
        Field("across", "To the right", "length", "1 %", shown_if=("do", ("shift",))),
        Field("down", "Down", "length", "0 px", shown_if=("do", ("shift",))),
    )

    @classmethod
    def summary(cls, settings):
        key = {"swap": "order", "extract": "show", "shift": "channel"}.get(settings["do"], "order")
        field = next(f for f in cls.fields if f.key == key)
        what = dict(field.choices).get(settings[key], "")
        return f"{'Moves' if key == 'channel' else 'Shows' if key == 'show' else 'Swaps'} {what[:1].lower()}{what[1:]}"

    @classmethod
    def predict(cls, shape, values):
        solid = values["do"] == "extract" and values["show"] == "opacity"
        return replace(shape, has_alpha=shape.has_alpha and not solid)

    @classmethod
    def apply(cls, picture, values):
        old = np.ascontiguousarray(picture.pixels[:, :, :3])
        names, do = ("red", "green", "blue"), values["do"]
        if do == "swap":
            new = old[:, :, ["rgb".index(c) for c in values["order"]]]
        elif do == "shift":
            across = values.length("across", picture.width, picture.dpi)
            down = values.length("down", picture.height, picture.dpi)
            new, place = old.copy(), names.index(values["channel"])
            new[:, :, place] = cv2.warpAffine(
                old[:, :, place].copy(), np.array([[1.0, 0, across], [0, 1.0, down]]),
                (picture.width, picture.height), borderMode=cv2.BORDER_REPLICATE,
            )  # fmt: skip
        else:
            show = values["show"]
            if show == "opacity":
                one = picture.pixels[:, :, 3] if picture.has_alpha else np.full(old.shape[:2], 255, np.uint8)
                return picture.with_pixels(cv2.merge([np.ascontiguousarray(one)] * 3))
            if show in names:
                one = old[:, :, names.index(show)].copy()
            else:
                part = ("hue", "saturation", "brightness").index(show)
                one = cv2.cvtColor(old, cv2.COLOR_RGB2HSV_FULL)[:, :, part].copy()
            new = cv2.merge([one] * 3)
        return picture.with_pixels(np.dstack([new, picture.pixels[:, :, 3]]) if picture.has_alpha else new)


COLOUR_STEPS = (
    Brightness, Exposure, Curves, Enhance, WhiteBalance, Temperature, Hue, Balance, Greyscale, Sepia, Invert,
    Threshold, ReplaceColour, ReduceColours, GradientMap, Channels,
)  # fmt: skip
