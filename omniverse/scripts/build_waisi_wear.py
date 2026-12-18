"""Bake the berth paint maps in metres. Requires NumPy and Pillow, never Kit."""
from pathlib import Path

import numpy as np
from PIL import Image

OUT = Path(__file__).resolve().parents[1] / 'materials/textures'

# Linear displayColor of the six 20- and 40-foot prototype palettes, in atlas order.
PAINT = ((.04, .21, .48), (.50, .11, .055), (.47, .50, .46),
         (.07, .36, .34), (.66, .52, .20), (.12, .24, .42))


def noise(rng, shape, rows, columns):
    field = rng.standard_normal((rows, columns), dtype='f')
    return np.asarray(Image.fromarray(field).resize(shape[::-1], Image.Resampling.BICUBIC))


def unit(a):
    return np.clip(a, 0., 1.)


def tint(paint, pattern, colour):
    blend = unit(pattern)[..., None]
    paint *= 1. - blend
    paint += blend * np.asarray(colour, dtype='f')


def srgb(rgb):
    return (unit(1.055 * np.power(unit(rgb), 1 / 2.4) - .055) * 255 + .5).astype('uint8')


def hull():
    """The shell runs from station -4 to 244, with its waterline at local z=0."""
    rng = np.random.default_rng(6222)
    shape = (384, 8192)
    z, y = np.indices(shape, dtype='f')
    z = 10.75 - (z + .5) * (11 / shape[0])
    y = -4 + (y + .5) * (248 / shape[1])
    grain = rng.standard_normal(shape, dtype='f')
    scale = noise(rng, shape, 128, 3100)
    fleck = scale + .65 * grain
    chalk = noise(rng, shape, 9, 143)
    rain = noise(rng, shape, 7, 1350) + .58 * noise(rng, shape, 16, 3080)

    # Stagger butt welds across the strakes. Keep the steel slightly uneven
    # between seams, with continuous paint runs crossing the welds.
    row = (z + .86) / 2.44
    column = (y + 4. + np.floor(row) * 4.1) / 10.8
    seam = np.minimum(abs((row + .5) % 1 - .5) * 2.44, abs((column + .5) % 1 - .5) * 10.8)
    weld = np.exp(-np.square(seam / .029))
    panel = rng.uniform(.88, 1.11, (5, 28)).astype('f')[row.astype(int), column.astype(int)]
    runoff = unit((z - 1) / 6)
    base = panel * (.90 + .40 * runoff + .08 * chalk + .04 * grain
                    + (.10 + .12 * runoff) * rain - .15 * weld)
    # Match the dark blue original while allowing diffuse chalking of its paint.
    rgb = unit(.58 * base)[..., None] * np.array([.054, .090, .128], dtype='f')
    salt = np.exp(-np.square((z - .88 - .14 * chalk - .05 * scale) / .46))
    tint(rgb, salt * (.23 + .094 * fleck), (.26, .28, .24))

    # Staining below the actual fairleads in build_waisi_vessel_detail.py.
    iron = np.zeros_like(z)
    for station in (33, 39, 66, 90, 138, 162, 188, 197):
        section = slice(int((station + 2) * 8192 / 248), int((station + 6) * 8192 / 248))
        fall = 7.62 - z[:, section]
        dy = y[:, section] - station + .025 * scale[:, section] + .04 * chalk[:, section]
        runoff = np.exp(-np.square(dy / .51)) * (.55 + .24 * rain[:, section])
        for border in (-.27, .24):
            runoff += .55 * np.exp(-np.square((dy - border) / rng.uniform(.035, .12)))
        iron[:, section] = unit(runoff * unit(fall * 6) * np.exp(-abs(fall) / rng.uniform(2., 5.)))

    # Scuffed patches left by fenders, with short horizontal scrapes and
    # irregular vertical run-off under the top rail and at the waterline.
    scar = np.zeros_like(z)
    for _ in range(96):
        station, height = rng.uniform(4, 235), rng.uniform(.7, 5.4)
        section = slice(int(station * 8192 / 248), int((station + 8) * 8192 / 248))
        dy = y[:, section] - station
        dz = z[:, section] - height + dy * rng.normal(0, .057) + .04 * scale[:, section]
        band = np.exp(-np.square(dy / rng.uniform(.4, 2.7)) - np.square(dz / rng.uniform(.038, .25)))
        scar[:, section] += band * (.40 + .20 * fleck[:, section])
    pitting = unit((rain + .25 * fleck - .60) * .44)
    rust = iron + pitting * (unit((z - 6) / 3) + salt) + .15 * weld * unit(fleck)
    tint(rgb, rust, (.34, .093, .024))
    tint(rgb, scar, (.22, .19, .15))
    rough = .54 + .072 * rain + .05 * grain + .16 * rust - .16 * salt + .08 * chalk
    # Millimetre-scale waviness and welding beads. Image rows run opposite to V.
    height = .003 * weld + .00052 * grain + .00048 * scale + .006 * noise(rng, shape, 16, 248)
    dv, du = np.gradient(height, 11 / shape[0], 248 / shape[1])
    normal = np.stack((-du, dv, np.ones_like(du)), axis=-1)
    normal /= np.linalg.norm(normal, axis=-1, keepdims=True)
    Image.fromarray(srgb(rgb)).save(OUT / "waisi_shell.jpg", quality=93, subsampling=0)
    Image.fromarray((unit(rough) * 255).astype('uint8')).resize((4096, 192)).save(
        OUT / 'waisi_shell_roughness.png')
    Image.fromarray((127.5 + 127.5 * normal).astype('uint8')).save(
        OUT / "waisi_shell_normal.jpg", quality=97, subsampling=0)


def sheet(rng, paint, long):
    """Side plate and pressed ribs in one island, padded to stop bleeding at distance."""
    shape = (256, 1024 if long else 512)
    width = 12.192 if long else 6.058
    z, y = np.indices(shape, dtype='f')
    z = 2.591 - (z + .5) * (2.591 / shape[0])
    y = (y + .5) * (width / shape[1]) - width / 2
    edge = np.minimum(np.minimum(2.473 - z, z - .118), width / 2 - abs(y) - .15)
    grit = rng.standard_normal(shape, dtype='f')
    weather = noise(rng, shape, 5, round(width * 2))
    drips = noise(rng, shape, 3, round(width * 15)) + .58 * noise(rng, shape, 9, round(width * 47))
    # Rib positions measured from the prototype. The mesh supplies their relief.
    pitch = .6551 if long else .6351
    rib = ((abs(y - .034) / pitch) % 1)
    rib = unit((.17 - abs(rib - .5)) * 28) * unit((z - .316) * 22) * unit((2.191 - z) * 22)
    seam = np.exp(-abs(edge) / .086)
    patina = .85 + .066 * weather + .047 * grit + .054 * drips - .21 * rib - .22 * seam
    rgb = patina[..., None] * np.array(paint, dtype='f')
    tint(rgb, .05 + .04 * weather, (.36, .40, .41))
    stain = unit(.52 * drips + .17 * grit - .24) * (seam + .30 * unit((z - 1.5) / .85))
    tint(rgb, stain, (.23, .072, .022))
    chips = np.zeros_like(z)
    for _ in range(round(width * 6)):
        dy = y - rng.uniform(-width / 2, width / 2)
        dz = z - rng.uniform(.16, 2.45) + .009 * grit + rng.normal(0, .14) * dy
        chips += np.exp(-np.square(dy / rng.uniform(.05, .35)) - np.square(dz / rng.uniform(.008, .033)))
    tint(rgb, .75 * chips * (.61 + .27 * grit), (.18, .087, .043))
    rough = .54 + .085 * weather + .04 * grit + .15 * seam + .17 * (stain + chips)
    return srgb(rgb), (unit(rough) * 255).astype('uint8')


def containers():
    rng = np.random.default_rng(655)
    rows = [[sheet(rng, paint, long) for long in (True, False)] for paint in PAINT]
    albedo, roughness = [
        np.concatenate([np.concatenate([panel[k] for panel in row], axis=1) for row in rows])
        for k in range(2)
    ]
    Image.fromarray(albedo).save(OUT / 'waisi_boxes.jpg', quality=93, subsampling=0)
    Image.fromarray(roughness).resize((768, 768)).save(OUT / 'waisi_boxes_roughness.png')


def runoff():
    """Tangent-space slopes of one 3.05 m × 2.59 m sheet, roughly 2 mm per texel."""
    rng = np.random.default_rng(2914)
    rows, cols = 1280, 1536
    height = np.zeros((rows, cols), dtype='f')
    # Narrow, wandering streams start below the top rail. Some end in a bead.
    for x in rng.uniform(0, cols, 78):
        end = rng.integers(140, rows)
        y = np.arange(end)
        centre = x + np.interp(y, np.arange(0, end, 64), rng.normal(0, 1.7, len(y[::64])))
        u = np.rint(centre).astype(int)[:, None] + np.arange(-12, 13)
        width = rng.uniform(1., 3.5) * (1. - .45 * y / end)
        stream = np.exp(-np.square((u - centre[:, None]) / width[:, None]))
        height[y[:, None], u % cols] += rng.uniform(.16, .57) * stream
    # Fine, isolated droplets cling to the paint between runs. Heights in mm.
    for _ in range(3600):
        x, y = rng.integers(0, cols), rng.integers(0, rows)
        rx = rng.uniform(.65, 2.45)
        ry = rx * rng.uniform(1., 1.85)
        dx, dy = np.arange(-3, 4), np.arange(-5, 6)[:, None]
        bead = unit(1. - (dx / rx)**2 - (dy / ry)**2)
        height[(y + dy) % rows, (x + dx) % cols] += bead * rx * .47
    du = (np.roll(height, -1, axis=1) - np.roll(height, 1, axis=1)) / 4.
    # Image row numbers increase downwards, opposite texture V.
    dv = np.gradient(height, 2., axis=0)
    normal = np.stack((-du, dv, np.ones_like(du)), axis=-1)
    normal /= np.linalg.norm(normal, axis=-1, keepdims=True)
    Image.fromarray(np.rint(127.5 + 127.5 * normal).astype('uint8')).save(OUT / 'waisi_runoff.png')


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True, parents=True)
    hull()
    containers()
    runoff()
