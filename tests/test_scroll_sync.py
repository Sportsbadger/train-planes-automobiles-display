from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(PROJECT_ROOT / "src"))

from scroll_sync import (  # noqa: E402
    DEFAULT_SCROLL_SPEED,
    SCROLL_REQUIRED_CYCLES,
    STATS_SCROLL_REQUIRED_CYCLES,
    ScrollCompletion,
    ScrollGeometry,
    ScrollMotion,
    departure_loop_frame,
    mode_scroll_required_cycles,
    parse_scroll_speed,
)


def test_scroll_completion_waits_for_required_cycles():
    completion = ScrollCompletion(required_cycles=2)

    completion.mark_cycle_complete()
    assert completion.completed_cycles == 1
    assert completion.complete is False

    completion.mark_cycle_complete()
    assert completion.completed_cycles == 2
    assert completion.complete is True

    completion.mark_cycle_complete()
    assert completion.completed_cycles == 2


def test_scroll_completion_requires_at_least_one_cycle():
    completion = ScrollCompletion(required_cycles=0)

    completion.mark_cycle_complete()

    assert completion.required_cycles == 1
    assert completion.complete is True


def test_mode_scroll_required_cycles_scrolls_stats_once():
    assert (
        mode_scroll_required_cycles("adsb-records")
        == STATS_SCROLL_REQUIRED_CYCLES
    )
    assert mode_scroll_required_cycles("adsb") == SCROLL_REQUIRED_CYCLES
    assert mode_scroll_required_cycles("plane-alert") == SCROLL_REQUIRED_CYCLES


def test_scroll_speed_defaults_and_validation():
    for value in (None, "", "invalid", "nan", "inf", "-inf"):
        assert parse_scroll_speed(value) == DEFAULT_SCROLL_SPEED
    assert parse_scroll_speed("30.5") == 30.5
    assert parse_scroll_speed("0") == 1.0
    assert parse_scroll_speed("999") == 200.0


def test_scroll_geometry_rises_pauses_and_moves_at_configured_rate():
    geometry = ScrollGeometry(120, 10, 20, initial_pause_s=1.0)
    assert geometry.position(0) == (0, 10)
    assert geometry.position(0.25) == (0, 5)
    assert geometry.position(1.0) == (0, 0)
    assert geometry.position(2.5) == (-20, 0)
    assert geometry.position(3.5) == (-40, 0)
    assert geometry.position(8.0) == (-120, 0)
    assert abs(geometry.duration_s - 7.66) < 1e-9


def test_scroll_position_is_equal_at_different_render_frame_rates():
    geometry = ScrollGeometry(200, 10, 30)
    slow = ScrollMotion(geometry)
    fast = ScrollMotion(geometry)
    for frame in range(21):  # simulate 10 FPS
        slow_result = slow.sample(frame / 10)
    for frame in range(121):  # simulate 60 FPS
        fast_result = fast.sample(frame / 60)
    assert slow_result == fast_result
    assert slow_result == (-20, 0)


def test_scroll_completion_respects_cycles_even_after_render_stall():
    geometry = ScrollGeometry(100, 10, 50)
    completion = ScrollCompletion(required_cycles=2)
    motion = ScrollMotion(geometry, completion)
    assert motion.sample(100) == (0, 10)
    assert motion.sample(100 + geometry.duration_s * 0.9) is not None
    assert completion.completed_cycles == 0
    # A skipped frame cannot complete two cycles at once.
    assert motion.sample(100 + geometry.duration_s * 3) == (0, 10)
    assert completion.completed_cycles == 1
    assert motion.sample(100 + geometry.duration_s * 4.1) is None
    assert completion.complete


def test_smooth_horizontal_scroll_discards_progress_lost_to_stalls():
    motion = ScrollMotion(ScrollGeometry(100, 0, 4, initial_pause_s=0), smooth_horizontal=True)

    times = (0, 0.25, 1, 1.125, 1.25, 2.25, 2.375, 2.5)
    assert [motion.sample(now) for now in times] == [
        (0, 0), (-1, 0), (-2, 0), (-2, 0), (-3, 0), (-4, 0), (-4, 0), (-5, 0)
    ]


def test_smooth_horizontal_scroll_completes_after_rendering_the_exit_and_pause():
    geometry = ScrollGeometry(2, 2, 4, initial_pause_s=0.5, exit_pause_s=0.25)
    completion = ScrollCompletion(required_cycles=2)
    motion = ScrollMotion(geometry, completion, smooth_horizontal=True)

    assert motion.sample(0) == (0, 2)
    assert motion.sample(0.25) == (0, 1)
    assert motion.sample(0.75) == (0, 0)
    assert motion.reading_pause_until(0.75) == 1
    assert motion.reading_pause_until(5) == 0
    assert motion.sample(5) == (-1, 0)
    assert motion.sample(6) == (-2, 0)
    assert motion.sample(6.125) == (-2, 0)
    assert completion.completed_cycles == 0
    assert motion.sample(6.25) == (0, 2)
    assert completion.completed_cycles == 1

    assert motion.sample(10) == (-1, 0)
    assert motion.sample(11) == (-2, 0)
    assert motion.sample(11.25) is None
    assert completion.complete


def test_train_loop_uses_shared_time_and_displays_odd_final_page():
    assert departure_loop_frame(0, 5, 10, 24, 24) == (0, 2, 0)
    assert departure_loop_frame(9.5, 5, 10, 24, 24) == (0, 2, 12)
    assert departure_loop_frame(10, 5, 10, 24, 24) == (2, 4, 0)
    assert departure_loop_frame(20, 5, 10, 24, 24) == (4, 0, 0)
    assert departure_loop_frame(30, 5, 10, 24, 24) == (0, 2, 0)


def test_train_loop_extends_period_if_scroll_is_slower_than_interval():
    assert departure_loop_frame(1, 3, 2, 24, 6) == (0, 2, 6)
    assert departure_loop_frame(4, 3, 2, 24, 6) == (2, 0, 0)
    assert departure_loop_frame(0, 0, 2, 24, 6) == (0, 0, 0)


def test_pair_rotation_starts_the_next_page_at_a_fractional_boundary():
    period = 2.9
    assert departure_loop_frame(3 * period, 10, period, 24, 24) == (6, 8, 0)

