"""Bake periodic wave slopes and cloud density. Run offline with NumPy and Pillow."""
from pathlib import Path

import numpy as np
from PIL import Image


def wave_normals(n=1024):
    rng = np.random.default_rng(4711)
    u = np.fft.rfftfreq(n, 96 / n)[None, :]
    v = np.fft.fftfreq(n, 96 / n)[:, None]
    k = np.maximum(np.hypot(u, v), 1e-8)
    slopes = np.zeros((n, n, 2))
    # Start from real noise so conjugate frequencies form a continuous surface.
    # Broad channel swell, crossing boat chop, and short wind ripples.
    for wavelength, heading, spread, rms in ((8.5, .56, 5, .032), (1.9, -.6, 3, .046), (.48, .33, 2, .059)):
        energy = np.fft.rfft2(rng.standard_normal((n, n)))
        alignment = (np.cos(heading)*u + np.sin(heading)*v) / k
        band = np.exp(-.5 * (np.log(k*wavelength)/.63)**2)
        height = energy * band * (.15 + np.abs(alignment)**spread) / k**2
        gradient = np.stack([np.fft.irfft2(1j * axis * height) for axis in (u, v)], axis=-1)
        slopes += gradient * (rms / np.sqrt(np.mean(np.sum(gradient**2, axis=-1))))
    normal = np.dstack((-slopes, np.ones((n, n))))
    normal /= np.linalg.norm(normal, axis=-1, keepdims=True)
    return np.rint((normal + 1) * 127.5).astype(np.uint8)


def cloud_density(n=1024):
    # A broad base with smaller eddies. Periodic spectral synthesis avoids
    # discontinuities when the dome projects the tile toward the horizon.
    rng = np.random.default_rng(812)
    k = np.hypot(np.fft.rfftfreq(n) * n, np.fft.fftfreq(n)[:, None] * n)
    spectrum = np.fft.rfft2(rng.standard_normal((n, n)))
    density = np.fft.irfft2(spectrum * (k*k + 16)**(-.84))
    return np.rint(np.clip(128 + 42 * density / density.std(), 0, 255)).astype(np.uint8)


if __name__ == "__main__":
    target = Path(__file__).resolve().parents[1] / "materials/textures"
    Image.fromarray(wave_normals()).save(target / "estuary_slopes.png")
    Image.fromarray(cloud_density()).save(target / "harbor_cloud_density.png")
