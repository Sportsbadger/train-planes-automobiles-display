from pathlib import Path
from threading import Event
from time import monotonic
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import record_writer
from scroll_sync import ScrollGeometry, ScrollMotion


@pytest.mark.parametrize("trigger", ["pause", "deadline", "shutdown"])
def test_writer_keeps_capture_time_and_drains(monkeypatch, tmp_path, trigger):
    saved = Event()
    writes = []

    def capture(path, aircraft, observed_at, timing):
        writes.append((path, aircraft, observed_at))
        saved.set()

    monkeypatch.setattr(record_writer, "save_aircraft_records", capture)
    monkeypatch.setattr(record_writer, "time", lambda: 12345)
    if trigger == "deadline":
        monkeypatch.setattr(record_writer.AdsbRecordWriter, "MAX_DEFERRAL_S", 0.04)
    path = tmp_path / "records.sqlite3"
    writer = record_writer.AdsbRecordWriter(path)
    try:
        writer.submit(["test-aircraft"])
        if trigger != "deadline":
            assert not saved.wait(timeout=0.02)
        if trigger == "pause":
            writer.set_pause(monotonic() + 1.0)
        if trigger == "shutdown":
            writer.close()
        assert saved.wait(timeout=1)
        assert writes == [(path, ("test-aircraft",), 12345)]
    finally:
        writer.close()


def test_scroll_motion_only_offers_the_reading_pause():
    motion = ScrollMotion(ScrollGeometry(width=60, height=10, speed=20))
    motion.sample(10)
    assert motion.reading_pause_until(10.25) == 0
    assert motion.reading_pause_until(10.5) == 11.5
    assert motion.reading_pause_until(11.5) == 0
    assert motion.reading_pause_until(14.52) == 0
