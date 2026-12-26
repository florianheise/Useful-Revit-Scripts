# Point cloud to Revit

A pyRevit extension that turns a linked ReCap point cloud into native Revit floors and straight walls. It is a prototype for Revit 2027 and building scans.

**Not yet run all the way through inside Revit.** See [What has been tested](#what-has-been-tested).

## Install

1. Install [pyRevit](https://github.com/pyrevitlabs/pyRevit/releases) 7.1.0 or later. Its release notes cover Revit 2023 to 2027.
2. Install 64-bit [Python](https://www.python.org/downloads/) 3.10 or later.
3. Download this repository and run `install_engine.bat` in this folder. It installs numpy and scipy into `%LOCALAPPDATA%\PointCloudToRevit`, separate from any other Python.
4. In Revit, open pyRevit > Settings > Custom Extension Directories, add this folder (the one holding `PointCloudToRevit.extension`), then save and reload.

A **Point Cloud** tab appears.

## Use

1. Link the ReCap file (`.rcp` or `.rcs`).
2. Open a 3D view and set a section box around the area. Start with one or two storeys. Include the floor and the ceiling.
3. Click **Detect**. It does not change the model. A plan of what it found opens in your browser.
4. Check the plan, then click **Create**. Choose which walls to keep, your wall and floor types, and how to handle levels. One undo removes everything.

Each new element's Comments parameter records the measured thickness and, for walls, the confidence.

## What to expect

It gives a first draft to check, not a finished model.

- Walls run from floor to the ceiling that was scanned, so a suspended ceiling gives walls that stop at it.
- A wall scanned from one side has no measurable thickness. You enter one, and the wall is placed behind the scanned face. The preview shows these dashed.
- Door and window openings are bridged, not modelled.
- Curved walls, columns, roofs, stairs and services are not modelled.
- Floors are flat, one per level. Voids of 1.5 m² or more are kept. Large furniture can look like a void.
- Glazed or thinly scanned walls are often missed.
- Shelving that reaches the ceiling can be taken for a wall.

## How it works

| Part | Runs in | Does |
| --- | --- | --- |
| `PointCloudToRevit.extension/lib` | Revit, through pyRevit | Reads points in tiles, creates elements |
| `PointCloudToRevit.extension/engine` | Its own Python | Finds floors and walls, draws the preview |

Revit limits how many points it returns per request, and returns an arbitrary subset if more would match. The add-on asks for 500,000 at a time. Any tile that comes back full is halved and read again, so no points are silently lost.

The two parts exchange files in `%LOCALAPPDATA%\PointCloudToRevit\jobs`. The points are deleted after each run and the results are kept.

Detection settings and their defaults are in `engine/pc2rvt/settings.py`.

## What has been tested

- **Detection:** made-up two-storey buildings with noise, furniture, doors, windows and a stair void. Wall ends came out within 30 mm and measured thickness within 5 mm at normal density.
- **A real laser scan:** three areas of a school from the [3DSES dataset](https://zenodo.org/records/13323342), by eye only. It found most of the main walls. It missed the stairwell and parts of the office walls that the scan covers thinly.
- **Revit calls:** the API calls compile against the Revit 2027 API. Reading and creating were run in IronPython 2.7 and 3.4 with a stand-in for Revit.
- **In Revit 2027:** Detect loads and starts reading. Its first run stopped because Revit rejected the size of the point request, which has been changed since.
- **Not tested:** the rest of Detect, Create, reading speed, and how Revit joins the new walls.

To run the tests: `pip install numpy scipy pytest`, then `pytest` in this folder.
