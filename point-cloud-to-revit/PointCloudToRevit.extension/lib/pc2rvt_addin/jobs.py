"""Job folders on the user's machine, and running the detection engine."""
import io
import json
import os
import time

import clr

clr.AddReference("System.Diagnostics.Process")
from System.Diagnostics import Process, ProcessStartInfo  # noqa: E402

HOME = os.path.join(os.environ["LOCALAPPDATA"], "PointCloudToRevit")
PYTHON = os.path.join(HOME, "venv", "Scripts", "python.exe")
EXTENSION = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ENGINE = os.path.join(EXTENSION, "engine")


def new_job():
    folder = os.path.join(HOME, "jobs", time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(folder)
    return folder


def write_json(path, data):
    # IronPython 2.7 cannot escape accented letters, so write them as they are.
    text = json.dumps(data, indent=1, ensure_ascii=False)
    with io.open(path, "w", encoding="utf-8") as f:
        f.write(text)


def read_json(path):
    with io.open(path, encoding="utf-8") as f:
        return json.load(f)


def latest_result(document_key):
    """(folder, result) of the newest finished job for this model, or None."""
    root = os.path.join(HOME, "jobs")
    if not os.path.isdir(root):
        return None
    for name in sorted(os.listdir(root), reverse=True):
        folder = os.path.join(root, name)
        result = os.path.join(folder, "result.json")
        if os.path.isfile(result):
            if read_json(os.path.join(folder, "job.json")).get("document") == document_key:
                return folder, read_json(result)
    return None


def run_engine(folder):
    """Run the detector and return its log. Raises RuntimeError if it fails."""
    info = ProcessStartInfo(PYTHON, '-m pc2rvt "{}"'.format(folder))
    info.WorkingDirectory = folder
    info.UseShellExecute = False
    info.CreateNoWindow = True
    info.RedirectStandardOutput = True
    info.RedirectStandardError = True
    # pyRevit may point these at its own Python.
    info.EnvironmentVariables.Remove("PYTHONHOME")
    info.EnvironmentVariables["PYTHONPATH"] = ENGINE
    process = Process.Start(info)
    errors = process.StandardError.ReadToEndAsync()
    output = process.StandardOutput.ReadToEnd()
    process.WaitForExit()
    if process.ExitCode != 0:
        raise RuntimeError(errors.Result.strip() or output.strip())
    return output.strip()


def open_file(path):
    """Open a file in its default program."""
    info = ProcessStartInfo(path)
    info.UseShellExecute = True
    Process.Start(info)
