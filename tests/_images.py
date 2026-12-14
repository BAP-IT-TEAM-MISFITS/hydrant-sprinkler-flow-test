"""Synthetic test images, generated in code and never written into the repository."""

import io

import numpy as np
from PIL import Image, ImageFilter


def noise_png(seed: int = 0, size: int = 64) -> bytes:
    """A sharp image: random grey-level noise."""
    pixels = np.random.default_rng(seed).integers(0, 256, (size, size), dtype=np.uint8)
    return _png(Image.fromarray(pixels))


def blurred_png(seed: int = 0, size: int = 64, radius: float = 3.0) -> bytes:
    """The same noise after a gaussian blur."""
    image = Image.open(io.BytesIO(noise_png(seed, size)))
    return _png(image.filter(ImageFilter.GaussianBlur(radius)))


def _png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()
