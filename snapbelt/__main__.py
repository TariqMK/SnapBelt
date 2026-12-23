"""Starts SnapBelt: the window, the command line or the self-test."""

import sys


def main():
    arguments = sys.argv[1:]
    if not arguments:
        from snapbelt import app_log
        from snapbelt.engine import datafolder
        from snapbelt.engine.errors import SnapBeltError

        try:  # first, so that a problem while the window opens is in the log too
            app_log.start(datafolder.open_folder())
        except SnapBeltError:
            pass  # the window explains it, and offers another folder
        try:
            from snapbelt.ui.window import show

            return show()
        except Exception:
            app_log.log.exception("SnapBelt could not start.")
            raise
    from snapbelt import console

    console.connect()
    if arguments == ["--self-test"]:
        from snapbelt.selftest import self_test

        return self_test()
    from snapbelt.cli import main as command_line

    return command_line(arguments)


if __name__ == "__main__":
    sys.exit(main())
