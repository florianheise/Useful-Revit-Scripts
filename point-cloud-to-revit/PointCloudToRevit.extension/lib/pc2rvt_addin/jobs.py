"""Job folders on the user's machine, and running the detection engine."""
import io
import json
import os
import re
import time

import clr

clr.AddReference("System.Diagnostics.Process")
from System.Diagnostics import Process, ProcessStartInfo  # noqa: E402
from System.IO import Directory  # noqa: E402

HOME = os.path.join(os.environ["LOCALAPPDATA"], "PointCloudToRevit")
JOBS = os.path.join(HOME, "jobs")
PYTHON = os.path.join(HOME, "venv", "Scripts", "python.exe")
EXTENSION = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ENGINE = os.path.join(EXTENSION, "engine")
NAME = "%Y%m%d-%H%M%S"  # job folders are named after their start time
MAY_BE_RUNNING = 3600  # seconds in which an unfinished job is left alone


def new_job():
    folder = os.path.join(JOBS, time.strftime(NAME))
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


def write_report(folder, lines):
    """Keep what Create reported beside the result, under the time it ran."""
    name = "create-report-{}.txt".format(time.strftime(NAME))
    with io.open(os.path.join(folder, name), "w", encoding="utf-8") as f:
        f.write(u"\n".join(lines) + u"\n")


def latest_result(document_key):
    """(folder, result) of the newest finished job for this model, or None."""
    if not os.path.isdir(JOBS):
        return None
    for name in sorted(os.listdir(JOBS), reverse=True):
        folder = os.path.join(JOBS, name)
        result = os.path.join(folder, "result.json")
        if os.path.isfile(result):
            if read_json(os.path.join(folder, "job.json")).get("document") == document_key:
                return folder, read_json(result)
    return None


def old_jobs():
    """Job folders that Create no longer needs, oldest first.

    That leaves the newest finished job of each model, and any that may still be running.
    Anything else in the folder is not ours and is left alone.
    """
    if not os.path.isdir(JOBS):
        return []
    old, documents = [], set()
    newest_running = time.strftime(NAME, time.localtime(time.time() - MAY_BE_RUNNING))
    for name in sorted(os.listdir(JOBS), reverse=True):
        folder = os.path.join(JOBS, name)
        if not re.match(r"\d{8}-\d{6}$", name) or not os.path.isdir(folder):
            continue
        if os.path.isfile(os.path.join(folder, "result.json")):
            try:
                document = read_json(os.path.join(folder, "job.json")).get("document")
            except (IOError, OSError, ValueError):
                document = None
            if document is not None and document not in documents:
                documents.add(document)
                continue
        elif name >= newest_running:
            continue
        old.append(folder)
    return old[::-1]


def folder_size(folder):
    """Bytes used by the files in a folder."""
    return sum(
        os.path.getsize(os.path.join(parent, name))
        for parent, _, names in os.walk(folder)
        for name in names
    )


def delete_jobs(folders):
    """Delete job folders. Returns the names of any that could not be deleted."""
    failed = []
    for folder in folders:
        try:
            Directory.Delete(folder, True)
        except Exception:  # .NET raises several unrelated types here
            failed.append(os.path.basename(folder))
    return failed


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
    """Open a file in its default program, or a folder in File Explorer."""
    info = ProcessStartInfo(path)
    info.UseShellExecute = True
    Process.Start(info)
