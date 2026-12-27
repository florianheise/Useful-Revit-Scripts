# -*- coding: utf-8 -*-
"""Open the guide to this tab in the browser."""
import io
import os

from pc2rvt_addin import help_page, jobs

if not os.path.isdir(jobs.HOME):
    os.makedirs(jobs.HOME)
path = os.path.join(jobs.HOME, "help.html")
with io.open(path, "w", encoding="utf-8") as f:
    f.write(help_page.build(jobs.EXTENSION))
jobs.open_file(path)
