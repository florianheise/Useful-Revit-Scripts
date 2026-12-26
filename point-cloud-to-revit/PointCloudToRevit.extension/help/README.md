# The guide behind the Help button

**Help** puts one page together from the files in `topics` and opens it in the browser. It works offline and does not need the detection engine.

To explain a new button, add one file to `topics`, such as `36-window-type.html`. No other file has to change:

    <!--
    title: Window type
    group: Tools
    buttons: Types.panel/Window type.pushbutton
    -->
    <p>What it does.</p>

- Topics are shown in the order of their file names. Without the number, the name is the address for links: `<a href="#window-type">Window type</a>`.
- `group` is `Start here`, `Tutorials`, `Tools` or `Problems`.
- `buttons` holds one or more button folders, separated by `;`. The topic is shown if at least one of them is installed. Leave the line out to show it always. Under `Tools`, the page shows their icons.
- A link to a topic that is not shown becomes plain text.
- A button that no topic under `Tools` names is still listed, with its title and tooltip.
- Put pictures in `images` as PNG, JPG or SVG, and use them as `src="images/name.svg"`. This repository is public, so do not use pictures of private scans.
- `<ol class="steps">` gives numbered steps, and `<p class="untested">` a note for what has not been run in Revit yet. Remove that note once it has.
