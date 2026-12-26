# -*- coding: utf-8 -*-
"""Open the folder with the files of each Detect run."""
import os

from pc2rvt_addin import jobs

if not os.path.isdir(jobs.JOBS):
    os.makedirs(jobs.JOBS)
jobs.open_file(jobs.JOBS)
