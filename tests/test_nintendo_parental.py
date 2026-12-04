"""Tests for screentime/nintendo_parental.py.

No pynintendoparental here: the protocol is tested against a fake API, so this
runs in the build sandbox with plain python3 and cannot break on a Nintendo
release.
"""

import asyncio
import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "nintendo_parental", ROOT / "screentime" / "nintendo_parental.py"
)
sidecar = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sidecar)

MODES = sidecar.Modes("WEEKLY", "FORCED")


class FakeDevice:
    def __init__(self, minutes=0.0):
        self.today_playing_time = minutes
        self.calls = []

    async def set_timer_mode(self, mode):
        self.calls.append(("timer_mode", mode))

    async def update_max_daily_playtime(self, minutes):
        self.calls.append(("limit", minutes))

    async def set_restriction_mode(self, mode):
        self.calls.append(("restriction_mode", mode))


class FakeApi:
    def __init__(self, **devices):
        self.devices = devices


def handle(api, request):
    return asyncio.run(sidecar.handle(api, request, MODES))


class TestTodaySeconds(unittest.TestCase):
    def test_whole_minutes_become_seconds(self):
        self.assertEqual(sidecar.today_seconds(FakeDevice(12)), 720)

    def test_fractional_minutes_are_kept(self):
        self.assertEqual(sidecar.today_seconds(FakeDevice(12.5)), 750)

    def test_a_missing_counter_is_zero(self):
        self.assertEqual(sidecar.today_seconds(object()), 0)


class TestProtocol(unittest.TestCase):
    def test_ping_lists_consoles(self):
        response = handle(FakeApi(XKW2=FakeDevice(), XKW1=FakeDevice()), {"op": "ping"})
        self.assertEqual(response, {"ok": True, "consoles": ["XKW1", "XKW2"]})

    def test_usage_reports_every_console(self):
        response = handle(
            FakeApi(XKW1=FakeDevice(30), XKW2=FakeDevice(0.5)), {"op": "usage"}
        )
        self.assertEqual(
            response["usage"],
            [
                {"serial": "XKW1", "today_playtime_s": 1800},
                {"serial": "XKW2", "today_playtime_s": 30},
            ],
        )

    def test_a_limit_sets_the_weekly_timer_and_todays_minutes(self):
        device = FakeDevice()
        handle(FakeApi(XKW1=device), {"op": "limit", "limits": {"XKW1": 120}})
        self.assertEqual(device.calls, [("timer_mode", "WEEKLY"), ("limit", 120)])

    def test_a_forced_limit_terminates_the_session(self):
        device = FakeDevice()
        handle(
            FakeApi(XKW1=device), {"op": "limit", "limits": {"XKW1": 0}, "forced": True}
        )
        self.assertEqual(
            device.calls,
            [("timer_mode", "WEEKLY"), ("limit", 0), ("restriction_mode", "FORCED")],
        )

    def test_an_unknown_serial_is_an_error(self):
        with self.assertRaises(LookupError):
            handle(FakeApi(XKW1=FakeDevice()), {"op": "limit", "limits": {"XKW9": 60}})

    def test_an_unknown_op_is_an_error(self):
        with self.assertRaises(ValueError):
            handle(FakeApi(), {"op": "reboot"})


if __name__ == "__main__":
    unittest.main()
