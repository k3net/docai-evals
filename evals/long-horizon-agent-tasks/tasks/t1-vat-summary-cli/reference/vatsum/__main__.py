import os
import sys

from .cli import main

try:
    sys.exit(main())
except BrokenPipeError:
    # the reader closed stdout early (e.g. `| head`); stop quietly, without a traceback
    os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    sys.exit(1)
