"""Start KPA Creator.

    python main.py              opens the window app
    python main.py info X.KPA   command line (see: python main.py --help)
"""
from kpa_creator.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
