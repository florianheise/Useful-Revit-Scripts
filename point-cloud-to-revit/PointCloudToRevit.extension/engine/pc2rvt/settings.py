"""Detection settings. Lengths in metres, angles in degrees."""

from dataclasses import dataclass, fields


@dataclass
class Settings:
    # Point spacing after thinning.
    spacing: float = 0.025
    density: float = 0.0  # points per m2 of surface after thinning, 0 to measure it

    # Floors and ceilings
    level_bin: float = 0.01
    min_level_area: float = 4.0
    min_storey_height: float = 1.8
    max_storey_height: float = 8.0
    min_slab_thickness: float = 0.08
    max_slab_thickness: float = 0.80
    floor_cell: float = 0.05
    level_tolerance: float = 0.40  # how far a scanned floor may be from a chosen level
    min_floor_opening: float = 1.5  # smaller holes are treated as furniture shadows

    min_annex_area: float = 8.0  # smallest room looked for off the main level

    # Walls
    min_wall_thickness: float = 0.07
    max_wall_thickness: float = 0.60
    default_wall_thickness: float = 0.20  # used where only one face was scanned
    min_wall_length: float = 0.50
    min_vertical_coverage: float = 0.50
    max_opening_width: float = 4.0

    # Roofs
    roof_cell: float = 0.10
    min_roof_area: float = 6.0
    max_roof_angle: float = 70.0

    @property
    def point_area(self):
        """Surface that one point stands for at least. More in a scan with gaps between points."""
        return max(self.spacing**2, 0.5 / self.density if self.density else 0.0)

    @classmethod
    def from_dict(cls, values):
        known = {f.name for f in fields(cls)}
        unknown = set(values) - known
        if unknown:
            raise ValueError("Unknown settings: " + ", ".join(sorted(unknown)))
        return cls(**values)
