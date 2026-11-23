"""Reading 'Cost: N' from vendor tooltips (user screenshots, 2026-11-15).

Five tooltips in three colours: blue (magic), white (normal) and grey
(socketed). Each image is the tooltip cut from a 1920x1080 screen: 640 px
wide, cost line 40 px from the top, "Right Click to Buy" at the bottom.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import cv2  # noqa: E402

try:
    import pytest  # type: ignore
except ImportError:
    class _MarkShim:
        @staticmethod
        def parametrize(*_args, **_kwargs):
            return lambda fn: fn

    class _PytestShim:
        mark = _MarkShim()

        @staticmethod
        def fixture(*_args, **_kwargs):
            return lambda fn: fn

    pytest = _PytestShim()  # type: ignore

from bot.price_ocr import read_cost, read_cost_detail  # noqa: E402
from bot.vision import TemplateStore                  # noqa: E402

CASES = [18954, 8268, 10588, 1578, 17646]
HIDDEN_DIGIT_CASES = [
    ((312, 320), "half of the last digit"),
    ((262, 275), "the first digit"),
    ((294, 309), "a middle digit"),
]


@pytest.fixture(scope="module")
def templates():
    return TemplateStore(os.path.join(ROOT, "templates"))


def _img(price):
    return cv2.imread(os.path.join(HERE, "data", f"tooltip_cost_{price}.png"))


@pytest.mark.parametrize("price", CASES)
def test_reads_each_tooltip(templates, price):
    got, why = read_cost_detail(_img(price), (80, 60), templates)
    assert got == price, why


def test_no_tooltip_reads_nothing(templates):
    img = cv2.imread(os.path.join(HERE, "data", "trade_akara.jpg"))
    assert read_cost(img, (300, 300), templates) is None


def test_without_templates_never_guesses():
    class Empty:
        _cache = {}
    assert read_cost(_img(1578), (80, 60), Empty()) is None


@pytest.mark.parametrize("cols, what", HIDDEN_DIGIT_CASES)
def test_hidden_digit_is_refused(templates, cols, what):
    """A digit under the cursor must never turn 1578 into 157 / 578 / 15:
    the shopper would think the item is cheap."""
    img = _img(1578).copy()
    img[38:60, cols[0]:cols[1]] = 0
    got, why = read_cost_detail(img, (80, 60), templates)
    assert got is None, f"{what}: read {got}"


if __name__ == "__main__":
    store = TemplateStore(os.path.join(ROOT, "templates"))
    checks = []
    for price in CASES:
        checks.append((f"tooltip {price}", lambda p=price: test_reads_each_tooltip(store, p)))
    checks.append(("no tooltip", lambda: test_no_tooltip_reads_nothing(store)))
    checks.append(("without templates", test_without_templates_never_guesses))
    for cols, what in HIDDEN_DIGIT_CASES:
        checks.append((f"hidden digit ({what})", lambda c=cols, w=what: test_hidden_digit_is_refused(store, c, w)))

    failures = 0
    for label, fn in checks:
        try:
            fn()
            print(f"PASS {label}")
        except Exception as exc:
            failures += 1
            print(f"FAIL {label}: {exc}")
    print(f"\n{len(checks) - failures} passed, {failures} failed")
    sys.exit(1 if failures else 0)
