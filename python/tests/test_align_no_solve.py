"""The Align screen without a plate solve (ui/align.py)."""

import builtins
import gettext
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from PiFinder.displays import get_display
from PiFinder.solver import _build_failed_solve
from PiFinder.types.positioning import PointingEstimate
from PiFinder.integrator import _apply_failed_solve
from PiFinder.ui import align
from PiFinder.ui.align import NO_SOLVE_MARGIN, UIAlign, no_solve_reason
from PiFinder.ui.fonts import Fonts

pytestmark = pytest.mark.unit


def _solution(stars):
    """The solution that the integrator publishes after a failed solve."""
    failed = _build_failed_solve(200.0, None, 5.0, centroid_count=stars)
    return _apply_failed_solve(PointingEstimate(), failed)


@pytest.mark.parametrize(
    "stars,headline",
    [
        (None, "No Solve Yet"),
        (0, "No stars"),
        (3, "Few stars: 3"),
        (4, "No star match"),
    ],
)
def test_the_reason_depends_on_the_number_of_stars(stars, headline):
    assert no_solve_reason(_solution(stars))[0] == headline


def test_no_attempt_yet_has_no_hint():
    assert no_solve_reason(None) == ("No Solve Yet", "")


def _screen(display, lang, stars):
    d = get_display(display)
    fonts = Fonts(
        d.base_font_size,
        d.bold_font_size,
        d.small_font_size,
        d.large_font_size,
        d.huge_font_size,
        d.resX,
        lang=lang,
    )
    image = Image.new("RGB", (d.resX, d.resY))
    texts = []
    draw = ImageDraw.Draw(image)
    draw_text = draw.text

    def text(xy, value, font, fill):
        texts.append((xy, value, font))
        draw_text(xy, value, font=font, fill=fill)

    draw.text = text
    camera = Image.new("L", (512, 512), 20)
    ImageDraw.Draw(camera).rectangle((200, 400, 300, 500), fill=200)
    screen = SimpleNamespace(
        display_class=d,
        fonts=fonts,
        colors=d.colors,
        screen=image,
        draw=draw,
        camera_image=camera,
        snapshot=SimpleNamespace(
            solution=lambda: _solution(stars),
            last_image_metadata=lambda: {"exposure_end": screen.image_time},
        ),
        image_time=100.0,
        _camera_frame=None,
        _camera_frame_time=None,
        visible_stars=[],
        align_mode=True,
    )
    UIAlign.plot_no_solve(screen)
    return screen, texts


@pytest.mark.parametrize("display", ["headless", "headless_176", "headless_320"])
@pytest.mark.parametrize("lang", ["en", "de", "es", "fr", "zh"])
@pytest.mark.parametrize("stars", [None, 0, 3, 123])
def test_the_text_fits_above_the_camera_image(display, lang, stars, monkeypatch):
    if lang != "en":
        locale = Path(align.__file__).parent.parent.parent / "locale"
        catalog = gettext.translation("messages", str(locale), [lang])
        monkeypatch.setattr(builtins, "_", catalog.gettext)
    screen, texts = _screen(display, lang, stars)
    d = screen.display_class
    for (x, y), value, font in texts:
        assert x + font.getlength(value) <= d.resX - NO_SOLVE_MARGIN, value
        assert y < d.resY // 2, value
    # The camera image shows below the text.
    assert screen.screen.getpixel((d.resX // 2, d.resY * 7 // 8))[0] > 200
    assert screen.align_mode is False
    assert screen.visible_stars is None


def test_a_new_exposure_updates_the_camera_image():
    screen, _texts = _screen("headless", "en", 0)
    below_text = (64, 112)
    screen.camera_image = Image.new("L", (512, 512))
    UIAlign.plot_no_solve(screen)
    assert screen.screen.getpixel(below_text)[0] > 200
    screen.image_time = 101.0
    UIAlign.plot_no_solve(screen)
    assert screen.screen.getpixel(below_text)[0] == 0
