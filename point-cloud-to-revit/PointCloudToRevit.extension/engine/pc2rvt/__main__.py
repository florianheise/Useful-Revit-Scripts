"""Usage: python -m pc2rvt <job folder>"""

import sys

from .job import run_job

if len(sys.argv) != 2:
    sys.exit(__doc__)
try:
    run_job(sys.argv[1])
except (OSError, ValueError, KeyError) as error:
    sys.exit("Detection failed: %s" % error)
