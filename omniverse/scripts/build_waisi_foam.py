"""Bake one seamless strip of aerated water for Waisi. Offline NumPy/Pillow only."""
from pathlib import Path

import numpy as np
from PIL import Image


def froth(height=256, width=1024):
    # Flow is along S. T runs from clear water to the frothy core. Both
    # margins dissolve in clear water so the ship's reflection shows through.
    rng = np.random.default_rng(90318)
    x, y = np.meshgrid(np.arange(width)/width, np.arange(height)/height)

    def field(nx, ny):
        noise = np.fft.rfft2(rng.standard_normal((height, width)))
        fx = np.fft.rfftfreq(width) * width / nx
        fy = np.fft.fftfreq(height)[:, None] * height / ny
        f = np.fft.irfft2(noise * np.exp(-.5 * (fx**2 + fy**2)))
        return f / np.std(f)

    # Stretch a folding foam network in the propeller slipstream, and
    # break the ripples into small clusters as air escapes near the edges.
    eddies = field(5, 3)
    u = ((x + .012 * eddies) * width).astype(int) % width
    v = ((y + .08 * field(6, 2)) * height).astype(int) % height
    streaks = field(13, 8)[v, u]
    bubbles = np.exp(-7 * field(54, 17)[v, u]**2)
    grit = rng.standard_normal(x.shape)
    density = .54 + .31 * eddies + .22 * streaks + .16 * field(75, 26) + .33 * bubbles + .12 * grit
    envelope = np.clip(1 - np.abs(2*y - 1)**1.35, 0, 1)
    alpha = np.clip(1.04 * density + 1.3 * (envelope-1), 0, 1) * envelope
    tint = np.clip(.98 * alpha + .07 * grit, 0, 1)[:, :, None]**1.48
    rgb = np.array([62, 106, 114]) + tint * np.array([171, 135, 119])
    return np.rint(np.dstack((rgb, alpha*255))).astype(np.uint8)


if __name__ == "__main__":
    target = Path(__file__).resolve().parents[1] / "materials/textures/waisi_prop_wash.png"
    # Kit watches texture files. Publish the completed image in one rename.
    baked = target.with_suffix(".baking.png")
    Image.fromarray(froth()).save(baked)
    baked.replace(target)
