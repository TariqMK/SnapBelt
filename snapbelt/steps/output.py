"""Steps that save files, and steps that copy, rename, move or delete the original."""

from pathlib import Path

from ..engine.errors import SnapBeltError
from ..engine.files import TYPES, clean_name, encode, file_type
from ..engine.profiles import print_profile
from ..engine.settings import Field
from ..engine.web import WEB_TYPES, encode_web
from .base import StepType

LOSSY = tuple(key for key, t in TYPES.items() if t.quality)


BACKGROUND = Field("background", "Colour behind transparent areas", "colour", "#ffffff")
FOLDER_HELP = "Empty means the run's output folder, or a SnapBelt folder beside each image."


def target_path(source, values, ending, base):
    """The path that the Folder and File name fields give for this image."""
    name = clean_name(values.text("name", clean_name))
    if not name:
        raise SnapBeltError("The file name is empty for this image.")
    folder = Path(values.text("folder", clean_name).strip()).expanduser()
    # An empty value inside a folder name must not climb up to another folder.
    if ".." in folder.parts:
        raise SnapBeltError('Folder: ".." is not allowed.')
    return base / folder / (name + ending)


def output_folder(source, out):
    return out / source.below if out else source.path.parent / "SnapBelt"


def name_problems(settings):
    return [] if settings["name"].strip() else ["File name: This field is empty."]


class Save(StepType):
    kind, label, group = "save", "Save", "Output"
    output, compare = True, "after"
    fields = (
        Field(
            "to",
            "Save to",
            "choice",
            "folder",
            (("folder", "A new file"), ("original", "Replace the original")),
        ),
        Field(
            "folder",
            "Folder",
            "text",
            "",
            shown_if=("to", ("folder",)),
            help=FOLDER_HELP,
        ),
        Field("name", "File name", "text", "{name}", shown_if=("to", ("folder",))),
        Field(
            "type",
            "File type",
            "choice",
            "same",
            (("same", "Same as the original"), *((key, t.label) for key, t in TYPES.items())),
            shown_if=("to", ("folder",)),
        ),
        Field("quality", "Quality", "number", 90, low=1, high=100, shown_if=("type", ("same", *LOSSY))),
        Field("lossless", "No quality loss", "switch", False, shown_if=("type", ("webp",))),
        Field(
            "profile",
            "Print profile",
            "file",
            "",
            optional=True,
            shown_if=("type", ("cmyk",)),
            files="profiles",
            help="The .icc file from your print shop gives exact colours. Without one they are approximate.",
        ),
        BACKGROUND,
        Field(
            "exists",
            "If the file exists",
            "choice",
            "number",
            (("number", "Add a number"), ("skip", "Leave it alone"), ("replace", "Replace it")),
            shown_if=("to", ("folder",)),
        ),
    )

    @classmethod
    def summary(cls, settings):
        if settings["to"] == "original":
            return "Replaces the original"
        kind = settings["type"]
        words = "Same file type" if kind == "same" else TYPES[kind].label if kind in TYPES else str(kind)
        return f"{words}, quality {settings['quality']}" if kind in LOSSY else words

    @classmethod
    def problems(cls, settings):
        if settings["to"] != "folder":
            return []
        if settings["type"] == "cmyk" and settings["profile"]:
            try:
                print_profile(settings["profile"])
            except SnapBeltError as error:
                return [f"Print profile: {error}"]
        return name_problems(settings)

    @classmethod
    def targets(cls, source, values, out):
        """Where this step saves, as (path, type, if it exists). out is the run's output folder."""
        if values["to"] == "original":
            kind, _ = file_type(source, "same")
            return [(source.path, kind, "original")]
        kind, ending = file_type(source, values["type"])
        return [(target_path(source, values, ending, output_folder(source, out)), kind, values["exists"])]

    @classmethod
    def render(cls, picture, values, kinds):
        """The bytes for each target, in the same order."""
        same = values["to"] == "original" or values["type"] == "same"
        colour = values.colour("background")
        quality = round(values.number("quality"))
        ink = print_profile(values["profile"]) if kinds == ["cmyk"] and values["profile"] else None
        return [encode(picture, kind, same, quality, values["lossless"], colour, ink) for kind in kinds]


class SaveForWeb(StepType):
    kind, label, group = "save-for-web", "Save for web", "Output"
    output, compare = True, "after"
    about = "Makes small files with standard web colours, and leaves out camera details and location."
    fields = (
        Field("folder", "Folder", "text", "", help=FOLDER_HELP),
        Field("name", "File name", "text", "{name}-web"),
        Field("type", "File type", "choice", "jpeg", tuple((key, TYPES[key].label) for key in WEB_TYPES)),
        Field(
            "quality",
            "Quality",
            "number",
            80,
            low=10,
            high=100,
            help="A PNG below 100 uses at most 256 colours. That suits drawings better than photos.",
        ),
        Field(
            "limit",
            "Largest size in KB",
            "number",
            "",
            low=1,
            optional=True,
            help="Lowers the quality of a photo until it fits. Empty means no limit.",
        ),
        Field("rights", "Keep author and copyright", "switch", True),
        BACKGROUND,
        Field(
            "exists",
            "If the file exists",
            "choice",
            "number",
            (("number", "Add a number"), ("skip", "Leave it alone"), ("replace", "Replace it")),
        ),
    )

    @classmethod
    def summary(cls, settings):
        kind = TYPES[settings["type"]].label if settings["type"] in TYPES else ""
        limit = settings["limit"]
        return f"{kind}, " + (f"at most {limit} KB" if limit not in ("", None) else f"quality {settings['quality']}")

    @classmethod
    def problems(cls, settings):
        return name_problems(settings)

    @classmethod
    def targets(cls, source, values, out):
        path = target_path(source, values, TYPES[values["type"]].ending, output_folder(source, out))
        return [(path, values["type"], values["exists"])]

    @classmethod
    def render(cls, picture, values, kinds):
        limit = values.number("limit") * 1000 if values.is_set("limit") else None
        quality, colour = round(values.number("quality")), values.colour("background")
        return [encode_web(picture, kind, quality, colour, limit, values["rights"]) for kind in kinds]


FULL_EXISTS = Field(
    "exists",
    "If the file exists",
    "choice",
    "number",
    (("number", "Add a number"), ("skip", "Leave it alone"), ("replace", "Replace it")),
)
EXISTS = Field(
    "exists", "If the file exists", "choice", "number", (("number", "Add a number"), ("skip", "Leave it alone"))
)


class CopyOriginal(StepType):
    kind, label, group = "copy-original", "Copy original", "Output"
    output, original, pixels, compare = True, "copy", False, "after"
    about = "Copies the untouched file, without the changes that the chain makes."
    fields = (
        Field("folder", "Folder", "text", "Originals", help=FOLDER_HELP),
        Field("name", "File name", "text", "{name}"),
        EXISTS,
    )

    @classmethod
    def summary(cls, settings):
        return f"To {settings['folder']}" if settings["folder"] else "To the output folder"

    @classmethod
    def problems(cls, settings):
        return name_problems(settings)

    @classmethod
    def targets(cls, source, values, out):
        return [(target_path(source, values, source.path.suffix, output_folder(source, out)), None, values["exists"])]


class MoveOriginal(StepType):
    kind, label, group = "move-original", "Rename or move original", "Output"
    output, original, pixels, compare = True, "move", False, "after"
    about = "Happens last, and only if everything else worked for that photo. Undo puts the file back."
    fields = (
        Field("name", "New name", "text", "{name}", help="The file ending stays the same."),
        Field("folder", "Folder", "text", "", help="Empty means the folder it is in now."),
        EXISTS,
    )

    @classmethod
    def summary(cls, settings):
        return f"{settings['name']}, in {settings['folder']}" if settings["folder"] else str(settings["name"])

    @classmethod
    def problems(cls, settings):
        if settings["name"].strip() == "{name}" and not settings["folder"].strip():
            return ["Set a new name or a folder."]
        return name_problems(settings)

    @classmethod
    def targets(cls, source, values, out):
        return [(target_path(source, values, source.path.suffix, source.path.parent), None, values["exists"])]


class DeleteOriginal(StepType):
    kind, label, group = "delete-original", "Delete original", "Output"
    output, original, pixels, compare = True, "delete", False, "after"
    about = (
        "Moves the original to the Trash. This happens last, and only if everything else worked for that photo. "
        "Undo puts the file back."
    )

    @classmethod
    def summary(cls, settings):
        return "To the Trash"

    @classmethod
    def targets(cls, source, values, out):
        return [(source.path, None, "delete")]
