"""Colours as people see them, and words for them."""

import numpy as np

WHITE = np.array([0.95047, 1.0, 1.08883])
TO_XYZ = np.array([[0.4124564, 0.3575761, 0.1804375], [0.2126729, 0.7151522, 0.0721750], [0.0193339, 0.1191920, 0.9503041]])
SHADE = 0.4  # how much a difference in lightness counts, because light and shadow change it


def linear(rgb):
    """sRGB from 0 to 255 as amounts of light from 0 to 1."""
    c = np.asarray(rgb, float) / 255
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def gamma(light):
    c = np.clip(light, 0, 1)
    return 255 * np.where(c <= 0.0031308, 12.92 * c, 1.055 * c ** (1 / 2.4) - 0.055)


def to_lab(rgb):
    xyz = linear(rgb) @ TO_XYZ.T / WHITE
    f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], axis=-1)


def to_rgb(lab):
    lab = np.asarray(lab, float)
    y = (lab[..., 0] + 16) / 116
    f = np.stack([y + lab[..., 1] / 500, y, y - lab[..., 2] / 200], axis=-1)
    xyz = np.where(f > 0.206893, f**3, (f - 16 / 116) / 7.787) * WHITE
    return gamma(xyz @ np.linalg.inv(TO_XYZ).T)


def apart(a, b):
    """Difference between colours in Lab, with less weight on light and shadow."""
    d = np.asarray(a, float) - np.asarray(b, float)
    return np.sqrt((SHADE * d[..., 0]) ** 2 + d[..., 1] ** 2 + d[..., 2] ** 2)


def name_of(rgb):
    """A plain name such as "Light Grey" or "Dark Brown"."""
    lightness, a, b = to_lab(rgb)
    chroma, hue = np.hypot(a, b), np.degrees(np.arctan2(b, a)) % 360
    if chroma < (7 if 25 < hue < 110 else 9) or lightness > 78 and chroma < 10:
        if lightness > 88:
            return "Warm White" if b > 4 else "White"
        if lightness > 78 and b > 3.5:
            return "Off White"
        for least, word in ((72, "Light Grey"), (45, "Grey"), (24, "Dark Grey")):
            if lightness > least:
                return ("Warm " if b > 3.5 and lightness > 45 else "") + word
        return "Black"
    shade = "Light " if lightness > 72 else "Dark " if lightness < 38 else ""
    if 25 <= hue < 105 and chroma < 45:
        if lightness > 72:
            return "Cream" if chroma < 25 else "Light Yellow" if hue > 80 else "Light Orange"
        if lightness > 55 and chroma < 22:
            return "Beige"
        return shade + ("Red Brown" if hue < 50 and chroma > 15 else "Brown")
    for end, word in ((20, "Pink" if lightness > 60 else "Red"), (45, "Red"), (70, "Orange"), (105, "Yellow"), (170, "Green"), (215, "Turquoise"), (300, "Blue"), (335, "Purple"), (361, "Pink" if lightness > 60 else "Red")):
        if hue < end:
            return shade + word


def balance(white):
    """Factors on the light of each colour that turn a scanned colour into white paint."""
    return linear([242, 242, 240]) / np.maximum(linear(white), 0.02)


def balanced(rgb, factors):
    return gamma(linear(rgb) * factors)
