"""Shows what a chain does to one image, on a reduced copy. Sizes and names stay those of the real image."""

import math
import threading
from collections import OrderedDict
from dataclasses import dataclass, field, replace

import cv2
import numpy as np

from .chain import Branch, Chain
from .errors import SnapBeltError
from .files import Picture, Shape, open_picture
from .metadata import Metadata
from .settings import Values


@dataclass(frozen=True)
class Look:
    """How the image looks at one point in the chain."""

    pixels: np.ndarray
    profile: bytes | None
    shape: Shape  # the real size, not the size of the reduced copy
    frame: tuple | None = None  # for a crop: left, top, right, bottom of what is kept, from 0 to 1
    about: bool = False  # the size was measured on the reduced copy, so it can be slightly off
    mask: np.ndarray | None = None  # after a selection step: what is selected
    sketch: tuple | None = None  # after an output step: (pixels or the bytes of an SVG, words), if not the picture

    @property
    def shown(self):
        """The pixels to show. What is not selected is darker, with a line around the selection."""
        if self.mask is None:
            return self.pixels
        out = self.pixels.copy()
        light = 0.35 + 0.65 * (self.mask[:, :, None] / 255)
        out[:, :, :3] = out[:, :, :3] * light
        inside = cv2.copyMakeBorder((self.mask > 127).astype(np.uint8), 1, 1, 1, 1, cv2.BORDER_REPLICATE)
        for colour, reach in ((0, 5), (255, 3)):
            near = cv2.morphologyEx(inside, cv2.MORPH_GRADIENT, np.ones((reach, reach), np.uint8))
            out[near[1:-1, 1:-1] > 0] = (*[colour] * 3, 255)[: out.shape[2]]
        return out


@dataclass
class Looks:
    first: Look
    after: dict = field(default_factory=dict)  # step place -> Look
    skipped: dict = field(default_factory=dict)  # branch name -> why a Filter stopped it
    failed: dict = field(default_factory=dict)  # branch name -> why it cannot be done


class Opened:
    """Keeps recently opened images, so a change to a setting does not read the file again."""

    def __init__(self, limit=400_000_000):
        self.limit, self.kept, self.lock = limit, OrderedDict(), threading.Lock()

    def __call__(self, source, long_edge):
        stat = source.path.stat() if source.path.exists() else None
        key = source.path, source.page, source.vector, stat and (stat.st_mtime_ns, stat.st_size), long_edge
        with self.lock:
            if key in self.kept:
                self.kept.move_to_end(key)
                return self.kept[key]
        picture = open_picture(source, long_edge)
        with self.lock:
            self.kept[key] = picture
            while len(self.kept) > 1 and sum(p.pixels.nbytes for p in self.kept.values()) > self.limit:
                self.kept.popitem(last=False)
        return picture


def up_to(chain, branch, step):
    """The part of the chain that leads to one step. branch is its number, or None for the main steps."""
    if branch is None:
        return Chain(chain.name, chain.steps[: step + 1], vector=chain.vector)
    b = chain.branches[branch]
    return Chain(chain.name, chain.steps, [Branch(b.name, b.steps[: step + 1], b.from_original)], chain.vector)


def _long(shape):
    return max(shape.width, shape.height) if shape and shape.width else math.inf


MOST_TOGETHER = 40  # photos in one preview


def look_together(chain, place, members, limit, opened=open_picture, tick=lambda: None):
    """The file that a step with `whole` makes from these photos, as (pixels, words).

    chain ends at that step. members are the photos of one file, in list order.
    """
    from .runner import Part

    step = (chain.branches[0] if chain.branches else chain).steps[-1]
    kind, parts, used = step.type, [], None
    for source in members[:MOST_TOGETHER]:
        tick()
        looks = look(chain, source, 480 if len(members) > 8 else 1000, opened)
        seen = looks.after.get(place)
        if seen is None:
            continue  # a Filter stopped it, or it cannot be done
        values = Values(
            step.type.fields,
            step.full_settings(),
            lambda name, source=source, shape=seen.shape: source.look_up(name, shape),
            f"|{source.path}|{source.index}|{place}",
        )
        values.photo_scale = seen.pixels.shape[1] / seen.shape.width
        values.scale = kind.drawn_at(values, limit) or values.photo_scale
        picture = Picture(seen.pixels, seen.shape.dpi, seen.profile, Metadata(), source)
        raw, info = kind.part(picture, values)
        parts.append(Part(source, info, raw=raw))
        used = used or values
    if len(parts) < kind.least:
        raise SnapBeltError(f"This needs at least {kind.least} photos.")
    pixels = kind.together(parts, used, tick)
    words = f"{len(parts):,} photos" if len(parts) > 1 else "1 photo"
    if len(members) > MOST_TOGETHER:
        words = f"the first {len(parts):,} of {len(members):,} photos"
    return pixels, words


BLANK = np.zeros((1, 1, 3), np.uint8)


def look(chain, source, limit, opened=open_picture, seed="", last=0):
    """Follow the chain with a copy whose long edge has about `limit` pixels wherever the image has that many.

    last: keep the pixels of only this many steps, because large copies of every step need too much memory.
    """
    source.header  # noqa: B018 - read once here, for the copy and the original
    source, shapes = source.again(), {}
    source.vector = chain.vector

    def values(step, place, shape, scale=1, image=None):
        return Values(
            step.type.fields,
            step.full_settings(),
            lambda name: source.look_up(name, shape),
            f"{seed}|{source.path}|{source.index}|{place}",
            scale,
            image or shape,
        )

    def predict(step, place, shape):
        problems = step.problems()
        if problems:
            raise SnapBeltError(problems[0])
        shapes[place] = shape = step.type.expect(shape, values(step, place, shape))
        return shape

    chain.follow(source.shape, predict, lambda *a: None, lambda *a: None)

    def smallest(name, steps, start):
        """The smallest long edge before the next resize. The copy needs enough detail for it."""
        found = math.inf
        for number in range(start, len(steps)):
            if steps[number].on:
                found = min(found, _long(shapes.get(f"{name}/{number}")))
                if steps[number].type and steps[number].type.resizes:
                    return found
        if name == "":
            found = min(
                [found, *(smallest(b.name, b.steps, 0) for b in chain.branches if b.on and not b.from_original)]
            )
        return found

    def scale_for(edge):
        return min(1.0, limit / edge)

    whole = source.shape
    edge = min(
        [_long(whole), smallest("", chain.steps, 0)]
        + [smallest(b.name, b.steps, 0) for b in chain.branches if b.on and b.from_original]
    )
    picture = opened(source, math.ceil(_long(whole) * scale_for(edge)))
    looks = Looks(Look(picture.pixels, picture.profile, whole))
    lists = {"": chain.steps} | {b.name: b.steps for b in chain.branches}

    def act(step, place, state):
        picture, shape, scale, about = state
        problems = step.problems()
        if problems:
            raise SnapBeltError(problems[0])
        new = step.type.expect(shape, values(step, place, shape))
        scaled, frame, sketch = values(step, place, shape, scale, picture), None, None
        try:
            if step.type.resizes:
                name, _, number = place.rpartition("/")
                want = scale_for(min(_long(new), smallest(name, lists[name], int(number) + 1)))
                size = max(1, round(new.width * want)), max(1, round(new.height * want))
                small = step.type.to_size(picture, size, scaled)
                picture, scale = step.type.settle(picture, small, step.full_settings()), want
            elif not step.type.output:
                frame = step.type.frame(picture, scaled)
                picture = step.type.do(picture, scaled)
            else:
                sketch = step.type.sketch(picture, scaled)
        except MemoryError:
            raise SnapBeltError("There was not enough memory for this image.") from None
        if new.width is None:  # only the pixels can tell, for example after Auto crop
            about = about or scale < 1
            new = replace(new, width=max(1, round(picture.width / scale)), height=max(1, round(picture.height / scale)))
        looks.after[place] = Look(
            picture.pixels, picture.profile, new, frame, about, picture.mask if step.type.selects else None, sketch
        )
        order.append(place)
        if last and len(order) > last:
            old = order[-last - 1]
            looks.after[old] = replace(looks.after[old], pixels=BLANK, mask=None, sketch=None)
        return picture, new, scale, about

    order = []
    chain.follow(
        (picture, whole, picture.width / whole.width, False),
        act,
        lambda place, why: looks.skipped.__setitem__(place, why),
        lambda place, step, why: looks.failed.__setitem__(place, f"{step.label}: {why}"),
    )
    return looks
