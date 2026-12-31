import sys

from .cli import main

if __name__ == "__main__":        # worker processes import this file again on Windows and macOS
    sys.exit(main())
