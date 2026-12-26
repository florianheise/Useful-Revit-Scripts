import pathlib
import sys

EXTENSION = pathlib.Path(__file__).parents[1] / "PointCloudToRevit.extension"
sys.path[:0] = [str(EXTENSION / "engine"), str(EXTENSION / "lib"), str(pathlib.Path(__file__).parent)]
