"""Run with: python -m unittest discover -s tests -p 'test_runtime*.py'."""
import unittest
from types import SimpleNamespace

import test_runtime_regressions as base


class TurnOnWindowTests(unittest.IsolatedAsyncioTestCase):
    """Between turning on and the first command, only a person's change is an override."""

    asyncSetUp = base.OverrideTests.asyncSetUp
    state = base.OverrideTests.state
    change = base.OverrideTests.change

    def turn_on(self):
        self.integration.async_call_later = lambda hass, delay, fn: (lambda: None)
        self.data['pl_expected_changes'].clear()
        self.change(SimpleNamespace(state='off', attributes={}), self.state(100))
        self.assertEqual(self.data['pl_turn_on_pending'], {'light.test'})

    async def test_report_without_a_user_is_not_judged(self):
        self.turn_on()
        self.change(self.state(100), self.state(30))
        self.assertFalse(self.data['overridden_lights'])

    async def test_user_change_is_an_override(self):
        self.turn_on()
        self.change(self.state(100), self.state(30, user='user'))
        self.assertIn('light.test', self.data['overridden_lights'])

    async def test_the_window_ends_if_no_command_follows(self):
        # For example both channels off, or a failed command awaiting its retry.
        self.turn_on()
        self.integration._now_ts = lambda hass: 100 + 0.3 + 5.1
        self.change(self.state(100), self.state(30))
        self.assertIn('light.test', self.data['overridden_lights'])


class LateReportTests(unittest.IsolatedAsyncioTestCase):
    """After the expected window, a report at the last target is not an override."""

    asyncSetUp = base.OverrideTests.asyncSetUp
    state = base.OverrideTests.state
    change = base.OverrideTests.change

    async def asyncSetUp(self):
        await base.OverrideTests.asyncSetUp(self)
        # A 10 s command sent at 87 with a 12 s window; the report comes at 100.
        self.expected.update(until=99, brightness_pct=40, start_brightness_pct=20,
                             color_temp_kelvin=3303, start_kelvin=2700)

    async def test_report_at_the_target_is_not_an_override(self):
        self.change(self.state(20, kelvin=2700), self.state(40, kelvin=3311))
        self.assertFalse(self.data['overridden_lights'])

    async def test_report_away_from_the_target_is_an_override(self):
        self.change(self.state(20, kelvin=2700), self.state(70, kelvin=3311))
        self.assertIn('light.test', self.data['overridden_lights'])

    async def test_one_channel_away_from_the_target_is_an_override(self):
        self.change(self.state(20, kelvin=2700), self.state(40, kelvin=4500))
        self.assertIn('light.test', self.data['overridden_lights'])

    async def test_user_change_to_the_target_is_still_an_override(self):
        # Decision: a person's change is an override wherever it lands.
        self.change(self.state(20, kelvin=2700), self.state(40, user='user', kelvin=3303))
        self.assertIn('light.test', self.data['overridden_lights'])

    async def test_the_cached_target_is_used_without_an_expected_entry(self):
        self.data['pl_expected_changes'].clear()
        self.data['pl_last_applied']['light.test'] = {'brightness_pct': 40, 'color_temp_kelvin': 3303}
        self.change(self.state(20, kelvin=2700), self.state(41, kelvin=3300))
        self.assertFalse(self.data['overridden_lights'])

    async def test_a_disabled_channel_is_not_compared(self):
        self.data['color_temp_enabled'] = False
        self.change(self.state(20, kelvin=2700), self.state(40, kelvin=4500))
        self.assertFalse(self.data['overridden_lights'])


class MissingValueTests(unittest.IsolatedAsyncioTestCase):
    """A ZHA group has no brightness or color temperature until its members report."""

    asyncSetUp = base.OverrideTests.asyncSetUp
    change = base.OverrideTests.change

    def state(self, brightness, kelvin=3000, user=None):
        attributes = {'color_temp_kelvin': kelvin}
        if brightness is not None:
            attributes['brightness'] = round(brightness * 255 / 100)
        return SimpleNamespace(state='on', name='Test', attributes=attributes,
                               context=SimpleNamespace(user_id=user))

    async def test_values_appearing_after_turn_on_and_after_the_window(self):
        # 18:46: brightness None -> 100 with no command yet; 18:49: kelvin
        # None -> 3058 two seconds after the window, against a 3055 K target.
        self.integration.async_call_later = lambda hass, delay, fn: (lambda: None)
        self.data['pl_expected_changes'].clear()
        self.change(SimpleNamespace(state='off', attributes={}), self.state(None, None))
        self.change(self.state(None, None), self.state(100, None))
        self.assertFalse(self.data['overridden_lights'])
        self.data['pl_expected_changes']['light.test'] = {
            'until': 97, 'brightness_pct': 37, 'color_temp_kelvin': 3055, 'settling': True, 'in_flight': False,
        }
        self.change(self.state(37, None), self.state(37, 3058))
        self.assertFalse(self.data['overridden_lights'])

    async def test_a_value_appearing_needs_no_turn_on_window(self):
        # "Transition when light turns on" off: there is no turn-on window.
        self.data['pl_expected_changes'].clear()
        self.change(self.state(None, None), self.state(100, None))
        self.change(self.state(100, None), self.state(100, None))
        self.change(self.state(100, None), self.state(100, 2000))
        self.assertFalse(self.data['overridden_lights'])

    async def test_a_value_disappearing_is_not_an_override(self):
        self.data['pl_expected_changes'].clear()
        self.change(self.state(60, 3000), self.state(None, None))
        self.assertFalse(self.data['overridden_lights'])

    async def test_a_user_setting_a_value_from_none_is_an_override(self):
        self.change(self.state(None, None), self.state(30, None, user='user'))
        self.assertIn('light.test', self.data['overridden_lights'])

    async def test_a_known_value_changing_away_is_still_an_override(self):
        self.data['pl_expected_changes'].clear()
        self.change(self.state(100, None), self.state(30, None))
        self.assertIn('light.test', self.data['overridden_lights'])


class ColorModeTests(unittest.IsolatedAsyncioTestCase):
    """A light in a color mode has no color temperature either, but it has reported."""

    change = base.OverrideTests.change

    async def asyncSetUp(self):
        await base.OverrideTests.asyncSetUp(self)
        # No active window; the last command sent was 40% at 3000 K.
        self.data['pl_expected_changes'].clear()
        self.data['pl_last_applied']['light.test'] = {'brightness_pct': 40, 'color_temp_kelvin': 3000}

    def state(self, brightness, kelvin=3000, mode='color_temp', user=None):
        return SimpleNamespace(
            state='on', name='Test', context=SimpleNamespace(user_id=user),
            attributes={'brightness': round(brightness * 255 / 100), 'color_temp_kelvin': kelvin,
                        'color_mode': mode})

    async def test_changing_to_a_color_is_an_override(self):
        for mode in ('hs', 'xy', 'rgb', 'rgbw', 'rgbww'):
            with self.subTest(mode=mode):
                self.data['overridden_lights'].clear()
                self.change(self.state(40), self.state(40, None, mode))
                self.assertIn('light.test', self.data['overridden_lights'])

    async def test_a_color_changing_to_white_away_from_the_target_is_an_override(self):
        self.change(self.state(40, None, 'xy'), self.state(40, 5000))
        self.assertIn('light.test', self.data['overridden_lights'])

    async def test_a_color_changing_to_white_at_the_target_is_not_an_override(self):
        # A late report of our own command.
        self.change(self.state(40, None, 'xy'), self.state(40, 3010))
        self.assertFalse(self.data['overridden_lights'])

    async def test_a_temperature_appearing_without_a_color_mode_is_not_an_override(self):
        # A ZHA group whose members have not reported has no color mode.
        self.change(self.state(40, None, None), self.state(40, 5000))
        self.assertFalse(self.data['overridden_lights'])

    async def test_a_temperature_disappearing_with_the_color_mode_is_not_an_override(self):
        self.change(self.state(40), self.state(40, None, None))
        self.assertFalse(self.data['overridden_lights'])

    async def test_a_color_is_ignored_when_color_temperature_control_is_off(self):
        self.data['color_temp_enabled'] = False
        self.change(self.state(40), self.state(40, None, 'xy'))
        self.assertFalse(self.data['overridden_lights'])


if __name__ == "__main__":
    unittest.main()
