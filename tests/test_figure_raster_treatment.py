"""Route treatment keeps source identity, screen contents and resolution policy."""
from pathlib import Path
import sys

import pytest
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from figure_raster_treatment import placement


@pytest.fixture
def binding(tmp_path):
    path = tmp_path / "module.png"
    im = Image.new("RGB", (530, 80), "white")
    ImageDraw.Draw(im).rectangle((12, 8, 510, 69), fill="black")
    im.save(path)
    return dict(path=str(path), sha256="fixture", clip=[0, 0, 530, 80], pixels=[530, 80])


def test_interface_keeps_bound_viewport_and_disallows_cutting_it(binding):
    review = dict(kind="interface", sourceSha256="fixture")
    assert placement(binding, review, 80, "green") == ([0, 0, 530, 80], [], 80)
    with pytest.raises(ValueError, match="must-preserve"):
        placement(binding, dict(review, contentViewportPx=[1, 1, 529, 79]), 80, "green")


def test_yellow_module_only_trims_white_and_stays_at_reviewed_narrow_width(binding):
    review = dict(kind="low-resolution-module", sourceSha256="fixture", approvedWidthMm=52)
    assert placement(binding, review, 80, "yellow") == ([12, 8, 511, 70], [], 52)
    with pytest.raises(ValueError, match="requires-approved-narrow-width"):
        placement(binding, dict(review, approvedWidthMm=80), 80, "yellow")


def test_citespace_uses_reviewed_masks_and_near_column_width(binding):
    review = dict(kind="citespace-network", sourceSha256="fixture",
                  contentViewportPx=[8, 4, 520, 72],
                  approvedNonContent=[dict(role="software-metadata", rect=[0, 0, 10, 12])])
    assert placement(binding, review, 80, "green") == ([8, 4, 520, 72], [[8, 4, 10, 12]], 79.8)
    with pytest.raises(ValueError, match="hash-mismatch"):
        placement(binding, dict(review, sourceSha256="stale"), 80, "green")
    with pytest.raises(ValueError, match="unapproved-mask-role"):
        placement(binding, dict(review, approvedNonContent=[dict(role="node", rect=[8, 4, 10, 12])]), 80, "green")
