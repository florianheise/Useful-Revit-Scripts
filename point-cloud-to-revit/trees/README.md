# Tree finder

The C# behind the **Find trees**, **Send to TreeID** and **Update from TreeID** buttons. It comes from the TreeID project's own Revit add-on, [TreeID pull request 2](https://github.com/florianheise/TreeID/pull/2) at commit `2462a18`, whose README has the full accuracy figures. The detection code is unchanged.

`./build.sh` compiles it to `PointCloudToRevit.extension/bin/PointCloudTrees.dll`. It needs the .NET 10 SDK, on any system. Run it after every change and commit the result, because people install the extension without building it.

| Path | What it is |
| --- | --- |
| `src/Detection`, `src/Scanning` | Finds and measures trees. No Revit needed. |
| `src/Export` | Converts coordinates, writes the TreeID file and talks to the TreeID server. No Revit needed. |
| `src/Revit` | The windows, reading the scan, drawing the trees |
| `tests` | `dotnet test tests` |

## What differs from the TreeID add-on

- It asks Revit for 500,000 points at a time. Revit 2027 rejected 1,000,000 when this extension asked for that many.
- It is compiled against the first Revit 2027 release. A file built against a later update does not load in an earlier one.
- pyRevit makes the buttons, so there is no installer or `.addin` file. It is one file, for Revit 2027 only.

- `AutomaticTrees` finds and places trees without a window, for the **Automatic** button.
- It sends trees straight to the TreeID app and brings the identifications back. This needs a TreeID app that has `/api/site`. The app's address and access code are kept in `%LOCALAPPDATA%\PointCloudToRevit\treeid.json`, not in the model.
- A tree copied in Revit gets its own id and number for good the first time it is sent.

Trees placed by either add-on are recognised by the other.
