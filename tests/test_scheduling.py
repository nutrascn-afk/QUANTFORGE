from backend.scheduling import next_cycle_sleep


def test_sleep_compensates_for_work_duration():
    assert next_cycle_sleep(60, 9) == 51
    assert next_cycle_sleep(60, 0) == 60


def test_slow_cycle_never_uses_negative_or_zero_sleep():
    assert next_cycle_sleep(60, 60) == 1
    assert next_cycle_sleep(60, 75) == 1


def test_invalid_or_negative_elapsed_is_bounded():
    assert next_cycle_sleep(0, -5) == 1
    assert next_cycle_sleep(60, -5) == 60
