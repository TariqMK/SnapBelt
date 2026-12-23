"""Steps that change a photo's details, and the date of the saved file."""

import os
from dataclasses import replace
from datetime import timedelta

from ..engine.errors import MissingValue, SnapBeltError
from ..engine.metadata import Metadata, orientation_only
from ..engine.settings import Field
from ..engine.stamps import Stamp, parse_date
from .base import StepType


class RemoveMetadata(StepType):
    kind, label, group = "remove-metadata", "Remove metadata", "Details"
    compare = "after"
    fields = (
        Field(
            "what",
            "Remove",
            "choice",
            "all",
            (("all", "Everything"), ("place", "Location only")),
            help="Colour profile and DPI stay, because they change how the image looks or prints. "
            "Location only also removes the camera maker's private notes, which can hold a position.",
        ),
    )

    @classmethod
    def summary(cls, settings):
        return "Location only" if settings["what"] == "place" else "Everything"

    @classmethod
    def apply(cls, picture, values):
        if values["what"] == "place":
            return replace(picture, meta=picture.meta.without_place(), meta_changed=True)
        # An unedited JPEG keeps its picture data as it is, so it still needs to say which way up it goes.
        turn = picture.source.header["turn"]
        meta = Metadata(exif=orientation_only(turn) if turn != 1 else b"")
        return replace(picture, meta=meta, meta_changed=True)


class SetMetadata(StepType):
    kind, label, group = "set-metadata", "Set metadata", "Details"
    compare = "after"
    about = "An empty field leaves that detail as it is."
    fields = (
        Field("title", "Title", "text", ""),
        Field("description", "Description", "lines", ""),
        Field("author", "Author", "text", ""),
        Field("copyright", "Copyright", "text", ""),
        Field("keywords", "Keywords", "text", "", help="Put a comma between them. They replace the ones in the photo."),
    )
    # The names that expressions and {tags} use for the same details.
    NAMES = {"description": "title", "author": "artist", "copyright": "copyright"}

    @classmethod
    def summary(cls, settings):
        used = [f.label.lower() for f in cls.fields if str(settings[f.key]).strip()]
        return ", ".join(used).capitalize() or "Nothing set yet"

    @classmethod
    def problems(cls, settings):
        return [] if any(str(settings[f.key]).strip() for f in cls.fields) else ["Fill in at least one detail."]

    @classmethod
    def texts(cls, values):
        found = {f.key: values.text(f.key).strip() for f in cls.fields}
        found["keywords"] = [word.strip() for word in found["keywords"].split(",") if word.strip()]
        return {key: value for key, value in found.items() if value}

    @classmethod
    def changes(cls, image, texts):
        return image.changed | {cls.NAMES[key]: text for key, text in texts.items() if key in cls.NAMES}

    @classmethod
    def predict(cls, shape, values):
        return replace(shape, changed=cls.changes(shape, cls.texts(values)))

    @classmethod
    def apply(cls, picture, values):
        texts = cls.texts(values)
        meta = picture.meta.with_text(texts)
        return replace(picture, meta=meta, meta_changed=True, changed=cls.changes(picture, texts))


class ShiftDate(StepType):
    kind, label, group = "shift-date", "Date taken", "Details"
    compare = "after"
    UNITS = ("days", "hours", "minutes", "seconds")
    fields = (
        Field(
            "mode",
            "Change",
            "choice",
            "shift",
            (("shift", "Move it by a time"), ("set", "Set it to a date")),
            help="Moving it corrects a camera clock that was wrong.",
        ),
        *(
            Field(unit, unit.capitalize(), "number", 0, shown_if=("mode", ("shift",)), help="Below 0 is earlier.")
            for unit in UNITS
        ),
        Field(
            "missing",
            "If there is no date",
            "choice",
            "leave",
            (("leave", "Leave the photo as it is"), ("file", "Start from the file's date")),
            shown_if=("mode", ("shift",)),
        ),
        Field(
            "date",
            "Date",
            "text",
            "{modified:yyyy-MM-dd HH:mm:ss}",
            shown_if=("mode", ("set",)),
            help="Such as 2026-05-01 14:30:00. {modified} is the file's date.",
        ),
    )

    @classmethod
    def summary(cls, settings):
        if settings["mode"] == "set":
            return "Set to a date"
        parts = [f"{settings[u]} {u}" for u in cls.UNITS if settings[u]]
        return "Moved by " + ", ".join(parts) if parts else "No change yet"

    @classmethod
    def work_out(cls, values):
        """The new date and how far it moved, or None to leave it."""
        if values["mode"] == "set":
            return parse_date(values.text("date")), None
        try:
            by = timedelta(**{unit: values.number(unit) for unit in cls.UNITS})
            old = values.look_up("exif.taken")
        except MissingValue:
            if values["missing"] == "leave":
                return None
            old = values.look_up("modified").replace(microsecond=0)
        except OverflowError:
            raise SnapBeltError("This time is too long.") from None
        try:
            return (old + by, by) if by else None
        except OverflowError:
            raise SnapBeltError("The new date would be out of range.") from None

    @classmethod
    def predict(cls, shape, values):
        new = cls.work_out(values)
        return replace(shape, changed=shape.changed | {"taken": new[0]}) if new else shape

    @classmethod
    def apply(cls, picture, values):
        new = cls.work_out(values)
        if not new:
            return picture
        return replace(
            picture,
            meta=picture.meta.with_taken(*new),
            meta_changed=True,
            changed=picture.changed | {"taken": new[0]},
        )


class FileDate(StepType):
    kind, label, group = "file-date", "File date", "Details"
    compare = "after"
    about = "This is the date your computer shows for the saved file."
    fields = (
        Field(
            "use",
            "Use",
            "choice",
            "taken",
            (("taken", "The date taken"), ("original", "The original file's date"), ("set", "A date you set")),
            help="A photo with no date taken gets the original file's date.",
        ),
        Field("date", "Date", "text", "2026-01-01 12:00:00", shown_if=("use", ("set",))),
        Field("read_only", "Make it read-only", "switch", False),
    )

    @classmethod
    def summary(cls, settings):
        way = {"taken": "Date taken", "original": "Same as the original"}.get(settings["use"], settings["date"])
        return f"{way}, read-only" if settings["read_only"] else way

    @classmethod
    def stamp(cls, values):
        if values["use"] == "set":
            when = parse_date(values.text("date"))
        else:
            when = values.look_up("date" if values["use"] == "taken" else "modified")
        if os.name == "nt" and when.year < 1980:
            raise SnapBeltError("Windows cannot use a file date before 1980.")
        return Stamp(when, values["read_only"])

    @classmethod
    def predict(cls, shape, values):
        cls.stamp(values)
        return shape

    @classmethod
    def apply(cls, picture, values):
        return replace(picture, stamp=cls.stamp(values))
