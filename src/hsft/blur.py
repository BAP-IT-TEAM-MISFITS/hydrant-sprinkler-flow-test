"""Photo sharpness: variance of the Laplacian of the grey-level image. Higher means sharper.

The score depends on image size and content, so a threshold must be calibrated on photos Ian has
marked acceptable or not; none is built in.
"""

import io

import numpy as np
from PIL import Image, UnidentifiedImageError


class UnreadableImageError(ValueError):
    """The bytes are not an image that can be scored."""


def blur_score(image: bytes) -> float:
    """Variance of the 4-neighbour Laplacian over the grey-level pixels."""
    try:
        with Image.open(io.BytesIO(image)) as opened:
            grey = np.asarray(opened.convert("L"), dtype=np.float64)
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as error:
        raise UnreadableImageError("the image could not be read") from error
    if grey.shape[0] < 3 or grey.shape[1] < 3:
        raise UnreadableImageError("the image is too small to score")
    laplacian = (
        grey[:-2, 1:-1] + grey[2:, 1:-1] + grey[1:-1, :-2] + grey[1:-1, 2:] - 4 * grey[1:-1, 1:-1]
    )
    return float(laplacian.var())
