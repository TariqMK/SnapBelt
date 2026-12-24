"""Steps that decide which images go further: Filter."""

from ..engine.conditions import why_not, words
from ..engine.errors import MissingValue, SkipImage
from ..engine.settings import Field
from .base import StepType


class Filter(StepType):
    kind, label, group = "filter", "Filter", "Flow"
    compare, pixels = "after", False
    fields = (
        Field(
            "condition",
            "Keep photos if",
            "condition",
            "width >= 800 and height >= 600",
            help="A photo without the detail, such as a date taken, does not match.",
        ),
    )

    @classmethod
    def summary(cls, settings):
        return words(settings["condition"])

    @classmethod
    def _decide(cls, image, values):
        text = values["condition"]
        try:
            matches = values.condition("condition")
        except MissingValue as reason:
            raise SkipImage(why_not(text, values.look_up) or str(reason)) from None
        if not matches:
            raise SkipImage(why_not(text, values.look_up) or f"It does not match: {text}")
        return image

    predict = apply = _decide
