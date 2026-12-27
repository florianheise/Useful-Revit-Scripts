# -*- coding: utf-8 -*-
"""The order, the choices and the report of the automatic conversion. Nothing here depends on Revit."""
from __future__ import division, unicode_literals

import re
import traceback

from pc2rvt_addin.plan import ROOF_WORDS, WALL_WORDS, guess_layers

LIKELY = 0.5  # confidence from which walls, doors and windows are made without asking

# (key, title, whether it needs the result of Detect), in the order in which they run
STEPS = (
    ("building", "Walls, floors, ceilings, columns and roofs", True),
    ("inserts", "Doors and windows", True),
    ("stairs", "Stairs", False),
    ("joinery", "Fixed joinery", True),
    ("services", "Lights, switches and power outlets", True),
    ("trim", "Gutters, barges and flashings", False),
    ("ground", "Ground", False),
    ("trees", "Trees", False),
    ("finishes", "Scanned finishes", False),
)
ONCE = ("building", "stairs", "trim", "ground")  # a second run would add a second set, or replace the first

FAULTS = (AttributeError, IndexError, KeyError, NameError, TypeError)  # their texts say little by themselves

MADE, NOTHING, FAILED, SKIPPED, LEFT, RUNNING = "Made", "Nothing made", "Failed", "Skipped", "Not run", "Running"


class Cancelled(Exception):
    """The user pressed Cancel while a step was running."""


class Outcome(object):
    """What came of one step."""

    def __init__(self, key, title):
        self.key, self.title, self.status = key, title, LEFT
        self.lines, self.checks, self.pages, self.seconds = [], [], [], 0.0
        self.trace = ""  # where in the code it failed, for the text report


def likely(result, minimum=LIKELY):
    """(the result without doubtful walls, openings and columns, words that count the doubtful ones, or None)."""
    storeys, walls, openings, posts = [], 0, 0, 0
    for storey in result["storeys"]:
        kept = []
        for wall in storey["walls"]:
            if wall["confidence"] < minimum:
                walls += 1
                continue
            sure = [o for o in wall["openings"] if o["confidence"] >= minimum]
            openings += len(wall["openings"]) - len(sure)
            kept.append(dict(wall, openings=sure))
        columns = [c for c in storey["columns"] if c["confidence"] >= minimum]
        posts += len(storey["columns"]) - len(columns)
        storeys.append(dict(storey, walls=kept, columns=columns))
    line = None
    if walls or openings or posts:
        line = "{}, {}, and {} in the other walls".format(
            counted(walls, "wall"), counted(posts, "column"), counted(openings, "door or window", "doors or windows")
        )
    return dict(result, storeys=storeys), line


def counted(number, one, many=None):
    return "{} {}".format(number, one if number == 1 else many or one + "s")


def choose_survey(names, remembered):
    """The drawing to use without asking, or None: one that was used before, or else the only one."""
    before = [name for name in names if any((remembered.get(name) or {}).values())]
    if len(before) == 1:
        return before[0]
    return names[0] if len(names) == 1 and names[0] not in remembered else None


def choose_layers(layers, remembered):
    """(layers with walls, layers with roof edges) of a drawing: those chosen before, or a guess from their names."""
    names = sorted(layers)
    if remembered is not None:
        return tuple([name for name in names if name in remembered.get(what, ())] for what in ("walls", "roof"))
    return guess_layers(names, WALL_WORDS), guess_layers(names, ROOF_WORDS)


def made_any(lines):
    """Whether the first line of a report counts anything that was made. What was skipped does not count."""
    first = re.split(r"\. |\.$", lines[0])[0] if lines else ""
    return any(int(number) for number in re.findall(r"(?<![\d.])\d+(?![\d.])", first))


def run_steps(outcomes, actions, after, clock, ask):
    """Run each step and keep going when one fails.

    actions[key](outcome) adds to the lines, checks and pages of its outcome. after() is called
    whenever something has changed, clock() gives seconds, and ask(outcome) tells after a
    cancelled step whether to go on with the others.
    """
    for outcome in outcomes:
        outcome.status, start = RUNNING, clock()
        after()
        go_on = True
        try:
            actions[outcome.key](outcome)
            outcome.status = MADE if made_any(outcome.lines) else NOTHING
        except Cancelled:
            outcome.status = SKIPPED
            outcome.lines.append("You cancelled this step.")
            go_on = ask(outcome)
        except Exception as error:  # one step must not stop the others, and .NET raises many types
            outcome.status = FAILED
            text = "{}".format(error).strip()
            if not text or isinstance(error, FAULTS):
                text = "Something is wrong in the add-on here ({}: {}).".format(type(error).__name__, text)
            outcome.lines.append(text)
            outcome.trace = traceback.format_exc()
        outcome.seconds = clock() - start
        after()
        if not go_on:
            break


def _escape(text):
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def duration(seconds):
    if seconds < 60:
        return "{:.0f} s".format(seconds)
    minutes = int(round(seconds / 60))
    return "{} min".format(minutes) if minutes < 60 else "{} h {} min".format(minutes // 60, minutes % 60)


LINES_SHOWN = 6

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Automatic conversion</title>
<meta name="viewport" content="width=device-width,initial-scale=1"><style>
:root{color-scheme:light}body{margin:0 auto;max-width:860px;padding:32px 24px 60px;font:16px/1.55 "Segoe UI",system-ui,sans-serif;color:#1d2733;background:#fff}
h1{margin:0 0 6px;font-size:28px}h2{margin:0;font-size:18px}p{margin:0 0 12px}.soft{color:#5b6670}
section{padding:18px 0;border-top:1px solid #d5dbe1}header{display:flex;flex-wrap:wrap;gap:4px 14px;align-items:baseline;margin-bottom:6px}
.status{font-weight:600}.Failed{color:#b3261e}.Made{color:#1b6e3c}.time{margin-left:auto}
ul{margin:0 0 10px;padding-left:22px}.check{padding:10px 14px;background:#fff4e9;border:1px solid #f3c79f;border-radius:6px}
details,.check{margin-bottom:12px}a{color:#b85200}summary{cursor:pointer}
</style></head><body><h1>Automatic conversion</h1>
"""


def _list(lines):
    return "<ul>" + "".join("<li>{}</li>".format(_escape(line.strip())) for line in lines) + "</ul>" if lines else ""


def make_page(name, outcomes, finished, notes=()):
    """The report as an HTML page. The pages of an outcome are (title, address)."""
    parts = [PAGE, "<p class=\"soft\">{}</p>".format(_escape(name))]
    counts = [(status, sum(o.status == status for o in outcomes)) for status in (MADE, NOTHING, FAILED, SKIPPED, LEFT)]
    if finished:
        parts.append("<p>This is a first draft. {}.</p>".format(
            ", ".join("{}: {}".format(status, count) for status, count in counts if count)
        ))
    else:
        parts.append("<p>Still running, or Revit was closed before the end. Reload the page to see more.</p>")
    parts.append(_list(notes))
    for o in outcomes:
        parts.append("<section><header><h2>{}</h2><span class=\"status {}\">{}</span>".format(
            _escape(o.title), o.status.split()[0], o.status
        ))
        if o.seconds:
            parts.append("<span class=\"soft time\">{}</span>".format(duration(o.seconds)))
        parts.append("</header>")
        parts.append(_list(o.lines[:LINES_SHOWN]))
        more = o.lines[LINES_SHOWN:]
        if more:
            parts.append("<details><summary>{} more</summary>{}</details>".format(counted(len(more), "line"), _list(more)))
        if o.checks:
            parts.append("<div class=\"check\"><b>Check</b>{}</div>".format(_list(o.checks)))
        if o.pages:
            parts.append("<p>{}</p>".format(" &nbsp; ".join(
                "<a href=\"{}\" target=\"_blank\">{}</a>".format(_escape(address), _escape(title)) for title, address in o.pages
            )))
        parts.append("</section>")
    return "\n".join(parts) + "\n</body></html>\n"


def as_text(outcomes):
    """The same report as plain lines."""
    lines = []
    for o in outcomes:
        lines.append("{}: {}".format(o.title, o.status))
        lines += ["  " + line for line in o.lines] + ["  Check: " + line for line in o.checks]
        lines += ["  " + line for line in o.trace.splitlines()]
    return lines
