# -*- coding: utf-8 -*-
"""Puts the guide together from the files in help/topics. See help/README.md for their format.

Only buttons that are installed are explained. A button without a topic of its own is
listed with its tooltip, so the guide never leaves one out.
"""
from __future__ import unicode_literals

import base64
import io
import os
import re

KINDS = {".png": "image/png", ".jpg": "image/jpeg", ".svg": "image/svg+xml"}
TOOLS = "Tools"


def _read(path):
    with io.open(path, encoding="utf-8") as f:
        return f.read()


def _picture(path):
    """An image as an address that needs no file beside the page."""
    with open(path, "rb") as f:
        data = base64.b64encode(f.read()).decode("ascii")
    return "data:" + KINDS[os.path.splitext(path)[1]] + ";base64," + data


def _escape(text):
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def read_topic(path):
    """A topic file: a comment with "name: value" lines, then the HTML of the topic."""
    head, body = re.match(r"\s*<!--(.*?)-->(.*)$", _read(path), re.S).groups()
    values = dict(
        [part.strip() for part in line.split(":", 1)] for line in head.strip().splitlines() if line.strip()
    )
    return {
        "id": re.sub(r"^\d+-", "", os.path.splitext(os.path.basename(path))[0]),
        "title": values["title"],
        "group": values["group"],
        "buttons": [name.strip() for name in values.get("buttons", "").split(";") if name.strip()],
        "body": body.strip(),
    }


def installed_buttons(extension):
    """Paths such as "Convert.panel/Detect.pushbutton" to the folders of the buttons."""
    tab = os.path.join(extension, "Point Cloud.tab")
    found = {}
    for panel in sorted(os.listdir(tab)):
        if panel.endswith(".panel"):
            for button in sorted(os.listdir(os.path.join(tab, panel))):
                if button.endswith(".pushbutton"):
                    found[panel + "/" + button] = os.path.join(tab, panel, button)
    return found


def _described(name, folder):
    """A topic made from the title and tooltip of a button."""
    values = {}
    bundle = os.path.join(folder, "bundle.yaml")
    if os.path.isfile(bundle):
        for key, value in re.findall(r"(?m)^(title|tooltip):[ \t]*(.+?)[ \t]*$", _read(bundle)):
            if value[0] in "\"'" and value[-1] == value[0]:
                value = value[1:-1]
            values[key] = value.replace("\\n", " ")
    title = values.get("title") or name.split("/")[-1].rsplit(".", 1)[0]
    return {
        "id": "button-" + re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-"),
        "title": title,
        "group": TOOLS,
        "buttons": [name],
        "body": "<p>" + _escape(values.get("tooltip", "")) + "</p>",
    }


def topics(extension):
    """The topics that fit the installed buttons, in the order in which they are shown."""
    buttons = installed_buttons(extension)
    folder = os.path.join(extension, "help", "topics")
    written = [read_topic(os.path.join(folder, n)) for n in sorted(os.listdir(folder)) if n.endswith(".html")]
    shown = [t for t in written if not t["buttons"] or any(name in buttons for name in t["buttons"])]
    explained = set(name for t in shown if t["group"] == TOOLS for name in t["buttons"])
    explained.add("Help.panel/Help.pushbutton")
    extra = [_described(name, buttons[name]) for name in sorted(buttons) if name not in explained]
    last = max([i + 1 for i, t in enumerate(shown) if t["group"] == TOOLS] or [len(shown)])
    return shown[:last] + extra + shown[last:]


def build(extension):
    """The whole guide as one HTML page."""
    buttons = installed_buttons(extension)
    shown = topics(extension)
    ids = set(t["id"] for t in shown)
    pictures = os.path.join(extension, "help", "images")

    def link(match):
        # A tool that is not installed is named without a link.
        return match.group(0) if match.group(1) in ids else match.group(2)

    def picture(match):
        return 'src="' + _picture(os.path.join(pictures, match.group(1))) + '"'

    menu, articles, group = [], [], None
    for t in shown:
        if t["group"] != group:
            group = t["group"]
            menu.append("<h2>" + _escape(group) + "</h2>")
        icons = ""
        for name in t["buttons"] if group == TOOLS else []:
            icon = os.path.join(buttons.get(name, ""), "icon.png")
            if name in buttons and os.path.isfile(icon):
                icons += '<img class="icon" alt="" src="' + _picture(icon) + '">'
        title = _escape(t["title"])
        body = re.sub(r'<a href="#([^"]+)">(.*?)</a>', link, t["body"], flags=re.S)
        body = re.sub(r'src="images/([^"]+)"', picture, body)
        menu.append('<a href="#' + t["id"] + '">' + title + "</a>")
        articles.append(
            '<article id="' + t["id"] + '"><p class="group">' + _escape(group) + "</p><h1>" + icons
            + title + "</h1>\n" + body + "\n</article>"
        )
    page = _read(os.path.join(extension, "help", "page.html"))
    return page.replace("{{menu}}", "\n".join(menu)).replace("{{topics}}", "\n".join(articles))
