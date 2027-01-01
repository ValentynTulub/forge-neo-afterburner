"""Windows only. Run with python -m unittest discover -s tests. No live GPU access."""
import contextlib
import ctypes
import importlib.util
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import neo_afterburner_win as bridge

REAL_MAPPING = bridge.mapping


def load_script(opts):
    path = Path(__file__).resolve().parents[1] / "scripts" / "forge_neo_afterburner.py"
    spec = importlib.util.spec_from_file_location("test_forge_script", path)
    module = importlib.util.module_from_spec(spec)
    fake = SimpleNamespace(shared=SimpleNamespace(opts=opts), script_callbacks=Mock())
    with patch.dict(sys.modules, modules=fake, gradio=Mock()):
        spec.loader.exec_module(module)
    return module


class Limits(unittest.TestCase):
    def setUp(self):
        # MACM 2.3, two entries, sole supported adapter at a nonzero index.
        self.data = [0] * (9 + 2 * 940)
        self.data[:6] = [0x4D41434D, 0x20003, 36, 2, 3760, 1]
        self.gpu = 9 + 940
        self.data[self.gpu] = 0x400 | 0x2000 | 0x4000
        self.power, self.temp = self.gpu + 43, self.gpu + 55
        self.data[self.power:self.power + 4] = [100, 35, 100, 100]
        self.data[self.temp:self.temp + 4] = [71, 65, 88, 83]
        self.data[self.gpu + 59] = 1  # temperature priority
        self.initial = self.data.copy()
        self.commands = []
        self.opts = SimpleNamespace(neo_ab_mode="Power limit (SDK)", neo_ab_limit=75)
        self.script = load_script(self.opts)
        self.enterContext(patch.multiple(
            bridge, mapping=self.mapping, locked=self.locked,
            find_window=Mock(return_value=0), register=Mock(return_value=0),
            open_map=Mock(side_effect=AssertionError("No real MACM access")),
        ))
        self.enterContext(patch.object(bridge.time, "sleep", return_value=None))

    def mapping(self, access):
        return contextlib.nullcontext((self.data, bridge.layout(self.data)))

    @contextlib.contextmanager
    def locked(self):
        yield
        if self.data[8]:
            self.assertEqual(self.data[8], 0xAB0001)
            self.commands.append(self.values())
            self.data[8] = 0

    def values(self):
        return self.data[self.power], self.data[self.temp]

    def enable_temp(self, power=False):
        self.opts.neo_ab_power_enabled = power
        self.opts.neo_ab_temp_enabled = True
        self.opts.neo_ab_temp_limit = 68

    def test_old_configuration_and_power_api(self):
        with self.script.generation():
            self.assertEqual(self.values(), (75, 71))
        self.assertEqual(self.data, self.initial)
        self.assertEqual(bridge.exchange(), 100)
        self.assertEqual(bridge.exchange(100, 80), 80)
        with self.assertRaises(RuntimeError):
            bridge.exchange(100, 90)

    def test_temp_only_with_priority(self):
        self.enable_temp()
        with self.script.generation():
            expected = self.initial.copy()
            expected[self.temp] = 68
            self.assertEqual(self.data, expected)
        self.assertEqual(self.data, self.initial)

    def test_dual_adapter_master_zero_with_real_view_bounds(self):
        # Exercise the view lengths with in-process storage, never a live mapping.
        values = self.initial[:9] + self.initial[self.gpu:] + [0] * 940
        values[5] = 0
        self.data = (ctypes.c_int32 * len(values))(*values)
        self.power, self.temp = 9 + 43, 9 + 55
        self.enable_temp(power=True)
        with patch.multiple(bridge, mapping=REAL_MAPPING, open_map=Mock(return_value=1),
                            map_view=Mock(return_value=ctypes.addressof(self.data)),
                            unmap=Mock(), close=Mock()):
            with self.script.generation():
                self.assertEqual(self.values(), (75, 68))
            self.assertEqual(list(self.data), values)
            self.assertEqual([call.args[-1] for call in bridge.map_view.call_args_list],
                             [36, 3760 + 36 + 59 * 4] * 2)

    def test_cli_and_off_ignore_sdk_checkboxes(self):
        self.enable_temp(power=True)
        self.opts.neo_ab_mode = "Off"
        with self.script.generation():
            self.assertEqual(self.data, self.initial)
        self.opts.neo_ab_mode = "Saved profiles (CLI)"
        self.opts.neo_ab_quiet, self.opts.neo_ab_restore = "2", "1"
        slots = []

        def profile(slot, on_sent=None):
            slots.append(slot)
            if on_sent:
                on_sent()

        with patch.object(bridge, "profile", profile), self.script.generation():
            self.assertEqual(slots, ["2"])
        self.assertEqual(slots, ["2", "1"])
        self.assertEqual(self.commands, [])

    def test_nested_both_and_interrupt(self):
        self.enable_temp(power=True)
        with self.assertRaises(KeyboardInterrupt):
            with self.script.generation(), self.script.generation():
                self.assertEqual(self.values(), (75, 68))
                raise KeyboardInterrupt
        self.assertEqual(self.commands, [(75, 68), (100, 71)])
        self.assertEqual(self.data, self.initial)

    def test_manual_override_is_per_field(self):
        self.enable_temp(power=True)
        with self.assertLogs("forge-neo-afterburner", "WARNING"):
            with self.script.generation():
                self.data[self.temp] = 69
        self.assertEqual(self.values(), (100, 69))

    def test_does_not_raise_or_restore_unchanged_limits(self):
        self.enable_temp(power=True)
        self.opts.neo_ab_temp_limit = 80
        with self.script.generation():
            self.assertEqual(self.values(), (75, 71))
            self.data[self.temp] = 67
        self.assertEqual(self.values(), (100, 67))

    def test_no_selection(self):
        self.opts.neo_ab_power_enabled = False
        with patch.object(bridge, "mapping") as mapping, self.script.generation():
            mapping.assert_not_called()
        self.assertEqual(self.commands, [])

    def test_atomic_rejection(self):
        for index, bad in [(1, 0x20000), (6, 4), (9, 0x2000), (self.gpu, 0x400),
                           (4, 188), (self.temp + 1, 69)]:
            with self.subTest(index=index):
                self.data = self.initial.copy()
                self.data[index] = bad
                before = self.data.copy()
                with self.assertRaises((ValueError, RuntimeError)):
                    bridge.lower_limits({"power": 75, "temperature": 68}, self.fail)
                self.assertEqual(self.data, before)

    def test_timeout_after_dispatch_still_restores(self):
        self.enable_temp(power=True)
        with self.assertLogs("forge-neo-afterburner", "WARNING"):
            with patch.object(bridge.time, "sleep", side_effect=[TimeoutError(), None]):
                with self.script.generation():
                    self.assertEqual(self.values(), (75, 68))
        self.assertEqual(self.data, self.initial)

    def test_first_adapter_and_short_v2_entry(self):
        self.data = self.initial[:9] + self.initial[self.gpu:self.gpu + 47]
        self.data[1] = 0x20000
        self.data[3:6] = [1, 188, 0]
        self.assertEqual(bridge.exchange(), 100)
        with self.assertRaises(RuntimeError):
            bridge.lower_limits({"temperature": 68}, self.fail)
