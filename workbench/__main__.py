"""The operator console runs from the portable distribution, without legacy host setup."""
import sys


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv and argv[0] == "console":
        from .console import main as console
        return console(argv[1:])
    from .cli import main as legacy
    return legacy(argv)


if __name__ == "__main__":
    raise SystemExit(main())
