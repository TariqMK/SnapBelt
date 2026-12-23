"""Steps that decide which images go further: Filter."""

from ..engine.errors import MissingValue, SkipImage
from ..engine.settings import Field
from .base import StepType


class Filter(StepType):
    kind, label, group = "filter", "Filter", "Flow"
    compare, pixels = "after", False
    fields = (
        Field(
            "condition",
            "Only continue if",
            "condition",
            "width >= 800 and height >= 600",
            help="An image with no value for a name, such as exif.iso, does not match.",
        ),
    )

    @classmethod
    def summary(cls, settings):
        return str(settings["condition"])

    @classmethod
    def _decide(cls, image, values):
        try:
            matches = values.condition("condition")
        except MissingValue as reason:
            raise SkipImage(str(reason)) from None
        if not matches:
            raise SkipImage(f"It does not match: {values['condition']}")
        return image

    predict = apply = _decide
