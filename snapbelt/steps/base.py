"""The base for a step type."""

from dataclasses import replace

import cv2
import numpy as np


class StepType:
    """A step type is a set of settings, plus how to predict and how to do its work.

    predict() gets a Shape and apply() gets a Picture. Both see .width, .height, .dpi and .has_alpha,
    so the size sums are written once and used by both.
    """

    kind = ""  # the name in chain files: never change it once released
    label = ""
    group = ""
    fields = ()
    more = ()  # keys of the settings that the form keeps under More
    names = ()  # more {tags} that this step can use
    output = False  # True if the step saves files
    collects = False  # True if it makes one file from many photos. See steps/together.py
    least = 1  # for collects: the fewest photos it can work with
    whole = False  # for collects: True if a preview needs the other photos too
    original = ""  # for a step that works on the original file itself: copy, move or delete
    pixels = True  # False if the step never looks at the picture
    about = ""  # shown above the settings, for something the settings do not say
    resizes = False  # True if to_size() can also make a reduced preview
    memory = 20  # the most bytes it needs for each pixel, with the photo itself. It limits how many run at once
    local = False  # True if a selection limits it to part of the picture
    moved = False  # True if it moves pixels, so an earlier selection no longer fits
    selects = False  # True if it changes the selection and not the picture
    compare = "split"  # how the window shows it: split (before and after), frame or after

    @classmethod
    def summary(cls, settings):
        """The settings in a few words, for the list of steps."""
        return ""

    @classmethod
    def frame(cls, picture, values):
        """For a crop: what is kept, as left, top, right, bottom from 0 to 1."""
        return

    @classmethod
    def sketch(cls, picture, values):
        """For an output step: what the preview shows, as (pixels or the bytes of an SVG, a few words about it).

        None shows the picture itself.
        """
        return

    @classmethod
    def problems(cls, settings):
        """Problems that need more than one setting to see. Each setting is already checked."""
        return []

    @classmethod
    def predict(cls, shape, values):
        """The shape after this step."""
        return shape

    @classmethod
    def apply(cls, picture, values):
        """A new picture. Never change the one given: branches share it."""
        return picture

    @classmethod
    def moves(cls, settings):
        """Whether these settings move pixels. The settings can still contain mistakes."""
        return cls.moved

    # Everything that runs a step uses these, so a selection works the same everywhere.

    @classmethod
    def expect(cls, shape, values):
        """predict(), with the selection."""
        new = cls.predict(shape, values)
        if cls.selects or not shape.selected:
            return new
        if cls.local:
            return replace(new, has_alpha=new.has_alpha or shape.has_alpha)
        return replace(new, selected=False) if cls.moves(values.settings) else new

    @classmethod
    def do(cls, picture, values):
        """apply(), with the selection."""
        return cls.settle(picture, cls.apply(picture, values), values.settings)

    @classmethod
    def settle(cls, old, new, settings):
        if cls.selects or not old.selected or new is old:
            return new
        if cls.local:
            return blend(old, new)
        return replace(new, mask=None) if cls.moves(settings) else new


def blend(old, new):
    """The new picture where the selection is, and the old one elsewhere."""
    x, y, wide, high = cv2.boundingRect(old.mask)
    if not wide:
        return old
    first, second = old.pixels, new.pixels
    clear = first.shape[2] == 4 or second.shape[2] == 4
    if clear:
        first, second = (
            p if p.shape[2] == 4 else np.dstack([p, np.full(p.shape[:2], 255, np.uint8)]) for p in (first, second)
        )
    out = first.copy()
    for top in range(y, y + high, 256):
        part = slice(top, min(top + 256, y + high)), slice(x, x + wide)
        mask = old.mask[part][:, :, None]
        if not clear:
            mask = mask.astype(np.uint16)
            out[part] = (first[part] * (255 - mask) + second[part] * mask + 127) // 255
            continue
        # Weigh colours by how solid they are, or hidden colours show at the edges.
        one, two = first[part].astype(np.uint32), second[part].astype(np.uint32)
        a, b = one[:, :, 3:] * (255 - mask.astype(np.uint32)), two[:, :, 3:] * mask
        solid = a + b
        mixed = (one[:, :, :3] * a + two[:, :, :3] * b + solid // 2) // np.maximum(solid, 1)
        out[part][:, :, :3] = np.where(solid > 0, mixed, two[:, :, :3])
        out[part][:, :, 3:] = (solid + 127) // 255
    return replace(new, pixels=out, pixels_changed=True)
