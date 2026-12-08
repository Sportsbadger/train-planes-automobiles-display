from pathlib import Path
from random import Random
import sys

import pytest
from PIL import Image, ImageDraw
from luma.oled.device import ssd1322

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from config import loadConfig
from oled import FastSSD1322, pack_mono_pixels


class CapturedSerial:
    def __init__(self):
        self.writes = []

    def command(self, *command):
        self.writes.append(("command", bytes(command)))

    def data(self, data):
        self.writes.append(("data", bytes(data)))

    def cleanup(self):
        pass


@pytest.mark.parametrize("width", [4, 8, 12, 124, 128, 256])
def test_batch_packing_matches_luma_across_row_boundaries(width):
    height = 11
    raw = Random(width).randbytes((width + 7) // 8 * height)
    crop = Image.frombytes("1", (width, height), raw)
    reference = ssd1322(CapturedSerial(), mode="1")
    expected = bytearray(width * height // 2)

    reference._render_mono(expected, crop.get_flattened_data())

    assert pack_mono_pixels(crop) == expected


@pytest.mark.parametrize("rotation", [0, 1, 2, 3])
def test_fast_driver_sends_the_same_commands_and_bytes_as_luma(rotation):
    baseline_serial, trial_serial = CapturedSerial(), CapturedSerial()
    baseline = ssd1322(baseline_serial, mode="1", rotate=rotation)
    trial = FastSSD1322(trial_serial, mode="1", rotate=rotation)
    assert trial_serial.writes == baseline_serial.writes

    image = Image.new("1", baseline.size)
    for left in (3, 4, 5):
        baseline_serial.writes.clear()
        trial_serial.writes.clear()
        image.paste(0, (0, 0, *image.size))
        draw = ImageDraw.Draw(image)
        draw.rectangle((left, 12, left + 10, 20), fill=1)
        draw.rectangle((44, 34, 49, 36), fill=1)
        baseline.display(image)
        trial.display(image)
        assert baseline_serial.writes
        assert trial_serial.writes == baseline_serial.writes

    baseline_serial.writes.clear()
    trial_serial.writes.clear()
    baseline.display(image.copy())
    trial.display(image.copy())
    assert baseline_serial.writes == trial_serial.writes == []


def test_fast_packing_is_opt_in(monkeypatch):
    monkeypatch.delenv("fastOledPacking", raising=False)
    assert loadConfig()["fastOledPacking"] is False
    monkeypatch.setenv("fastOledPacking", "True")
    assert loadConfig()["fastOledPacking"] is True
