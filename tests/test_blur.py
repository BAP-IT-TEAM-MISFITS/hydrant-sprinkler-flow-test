"""E. Blur score: variance of the Laplacian. Ordering only, never an absolute threshold."""

import pytest

from hsft.blur import UnreadableImageError, blur_score
from tests._images import blurred_png, noise_png


@pytest.mark.parametrize("seed", range(5))
def test_sharp_image_scores_above_blurred_image(seed: int) -> None:
    assert blur_score(noise_png(seed)) > blur_score(blurred_png(seed))


def test_more_blur_scores_lower() -> None:
    assert blur_score(blurred_png(radius=1)) > blur_score(blurred_png(radius=4))


def test_score_is_deterministic() -> None:
    assert blur_score(noise_png(7)) == blur_score(noise_png(7))


def test_unreadable_bytes_raise() -> None:
    with pytest.raises(UnreadableImageError):
        blur_score(b"not an image")


def test_tiny_image_raises() -> None:
    with pytest.raises(UnreadableImageError):
        blur_score(noise_png(size=2))
