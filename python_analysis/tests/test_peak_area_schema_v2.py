from types import SimpleNamespace

from python_analysis.export_hex_check_data import _collect_and_link_event_records
from python_analysis.hex_check_classes import PeakArea, PeakHeight


def _channel(sub_event_number: int) -> SimpleNamespace:
    return SimpleNamespace(
        internal_event_number=1,
        event_number=17,
        sub_event_number=sub_event_number,
        channel_number=1,
        peak_area_list=[],
        peak_height_list=[],
    )


def test_peak_area_decodes_corrected_word_semantics() -> None:
    channel = _channel(0)
    area = PeakArea.from_ints(
        channel,
        0xF88E,
        0xFFFF0A78,
        0xFFFFE64C,
        77_820,
        77_808,
        77_872,
    )

    assert area.max_peak_raw == 0xF88E
    assert area.max_peak_adc == -120
    assert area.full_integral == -62_856
    assert area.partial_integral == -6_580
    assert area.full_integral_raw == 0xFFFF0A78
    assert area.partial_integral_raw == 0xFFFFE64C
    assert area.area_total == area.full_integral
    assert area.area_begin_to_max == area.partial_integral
    assert area.status_code == PeakArea.STATUS_VALID
    assert area.is_charge_parent


def test_zero_integral_with_stale_max_time_is_not_a_charge_parent() -> None:
    area = PeakArea.from_ints(_channel(0), 0xFF2A, 0, 0, 77_820, 17_898_284, 17_898_292)

    assert area.max_peak_adc == -14
    assert area.status_code == PeakArea.STATUS_ZERO_INTEGRAL | PeakArea.STATUS_INVALID_TIMING
    assert not area.is_charge_parent


def test_height_links_to_parent_across_subevents() -> None:
    area_channel = _channel(0)
    height_channel = _channel(1)
    area_channel.peak_area_list = [
        PeakArea.from_ints(area_channel, 0xF88E, 0xFFFFFF00, 0xFFFFFF80, 112, 100, 124)
    ]
    height_channel.peak_height_list = [
        PeakHeight(channel=height_channel, position=3, time_ns=112, height=-120),
        PeakHeight(channel=height_channel, position=0, time_ns=200, height=-10),
    ]
    event = SimpleNamespace(
        sub_events=[
            SimpleNamespace(channels=[area_channel]),
            SimpleNamespace(channels=[height_channel]),
        ]
    )

    areas, heights, next_object_id, next_subpeak_id = _collect_and_link_event_records(event, 10, 20)

    assert next_object_id == 11
    assert next_subpeak_id == 22
    assert areas[0]["n_subpeaks"] == 1
    assert heights[0]["parent_peak_object_id"] == 10
    assert heights[0]["link_status_code"] == 0
    assert heights[1]["parent_peak_object_id"] == -1
    assert heights[1]["link_status_code"] == 1
