"""SnapBelt: apply a chain of image steps to many images at once."""

import logging

# Only the window keeps a log. Without this, the command line would print errors twice.
logging.getLogger("snapbelt").addHandler(logging.NullHandler())
