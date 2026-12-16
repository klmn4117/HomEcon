import pytest
from PIL import Image, ImageDraw


@pytest.fixture
def crop_tools():
    pytest.importorskip("cv2")
    import numpy as np

    from backend.receipt_crop import crop_receipt

    return np, crop_receipt


def test_sideways_receipt_without_exif_is_rotated_before_crop(crop_tools):
    np, crop_receipt = crop_tools
    from backend.receipt_crop import prepare_receipt

    photo = Image.new("RGB", (800, 1200), "#a16d43")
    draw = ImageDraw.Draw(photo)
    draw.rectangle((180, 170, 610, 1050), fill="#eef2f3")
    draw.rectangle((215, 240, 300, 270), fill="#000000")
    upright = np.asarray(photo)

    actual, rotated = prepare_receipt(np.rot90(upright))

    assert rotated
    assert np.array_equal(actual, crop_receipt(upright))


@pytest.mark.parametrize("irregular", [False, True])
def test_crop_keeps_receipt_text_pixels(crop_tools, irregular):
    np, crop_receipt = crop_tools
    image = Image.new("RGB", (800, 1200), "#a16d43")
    draw = ImageDraw.Draw(image)
    if irregular:
        draw.polygon(
            [
                (225, 215),
                (510, 215),
                (580, 290),
                (580, 895),
                (505, 970),
                (225, 970),
                (165, 895),
                (165, 290),
            ],
            fill="#eef2f3",
        )
    else:
        draw.rectangle((165, 215, 580, 970), fill="#eef2f3")
    draw.rectangle((205, 330, 245, 360), fill="#000000")
    draw.rectangle((485, 845, 540, 870), fill="#000000")

    original = np.asarray(image)
    actual = crop_receipt(original)

    assert actual.shape[0] < original.shape[0]
    assert actual.shape[1] < original.shape[1]
    assert np.shares_memory(actual, original)
    assert np.count_nonzero((actual == 0).all(axis=2)) == np.count_nonzero(
        (original == 0).all(axis=2)
    )
    if irregular:
        assert actual.shape[1] >= 550


def test_keep_image_without_reliable_paper_region(crop_tools):
    np, crop_receipt = crop_tools
    image = Image.new("RGB", (700, 1000), "white")
    ImageDraw.Draw(image).text((10, 40), "FULL IMAGE", fill="black")
    pixels = np.asarray(image)

    assert crop_receipt(pixels) is pixels
