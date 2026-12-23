"""Errors whose text is written for the user."""


class SnapBeltError(Exception):
    """Something the user can act on. The message is shown as it is."""


class MissingValue(SnapBeltError):
    """An image has no value for a name, for example a photo with no ISO."""


class UnknownYet(SnapBeltError):
    """A value that is only known once the image has been processed."""


class Cancelled(Exception):
    """The user stopped the run."""


class SkipImage(Exception):
    """A Filter step decided that this image goes no further."""
