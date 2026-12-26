"""Run with: python -m unittest discover -s tests -p 'test_runtime*.py'."""
import asyncio
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from runtime_support import FakeConfigEntries, load_runtime


class SplitUpdateTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.runtime = load_runtime()
        self.control = self.runtime.control
        self.state = SimpleNamespace(state='on', attributes={})
        self.data = {'lights': ['light.test'], 'split_service_calls': True, 'transition': 5}
        self.calls = []
        async def call(domain, service, payload, **kwargs):
            self.calls.append((service, payload))
        self.hass = SimpleNamespace(
            config_entries=FakeConfigEntries({'entry': self.data}),
            states=SimpleNamespace(get=lambda eid: self.state),
            services=SimpleNamespace(async_call=call),
        )
        self.control._compute_phase_with_optional_override = lambda *args: 0.5

    async def update_during(self, change):
        async def sleep(delay):
            change()
        with patch.object(self.control.asyncio, 'sleep', sleep):
            await self.control.async_update_lights_for_entry(self.hass, 'entry', force=True)

    async def test_off_during_transition_skips_color_step(self):
        await self.update_during(lambda: setattr(self.state, 'state', 'off'))
        self.assertEqual(len(self.calls), 1)

    async def test_disabled_during_transition_skips_color_step(self):
        await self.update_during(lambda: self.data.update(enabled=False))
        self.assertEqual(len(self.calls), 1)

    async def test_reloaded_entry_skips_old_color_step(self):
        await self.update_during(lambda: self.hass.config_entries.set_runtime('entry', dict(self.data)))
        self.assertEqual(len(self.calls), 1)

    async def test_color_control_disabled_during_transition(self):
        await self.update_during(lambda: self.data.update(color_temp_enabled=False))
        self.assertEqual(len(self.calls), 1)

    async def test_eligible_light_receives_both_steps(self):
        await self.update_during(lambda: None)
        self.assertEqual(len(self.calls), 2)
        self.assertIn('color_temp_kelvin', self.calls[1][1])
        self.assertFalse(self.data['pl_update_tasks'])

    async def test_pending_update_can_be_cancelled(self):
        waiting = asyncio.Event()
        async def sleep(delay):
            waiting.set()
            await asyncio.Event().wait()
        with patch.object(self.control.asyncio, 'sleep', sleep):
            task = asyncio.create_task(self.control.async_update_lights_for_entry(self.hass, 'entry', force=True))
            await waiting.wait()
            self.control.cancel_pending_light_updates(self.data)
            # The caller may be a script; it carries on.
            await task
        self.assertEqual(len(self.calls), 1)
        self.assertFalse(self.data['pl_update_tasks'])


class OverrideTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.runtime = load_runtime()
        self.integration = self.runtime.package
        self.listeners = []
        def listen(hass, ids, callback):
            self.listeners.append(callback)
            return lambda: self.listeners.remove(callback)
        self.integration.async_track_state_change_event = listen
        self.integration._now_ts = lambda hass: 100
        self.entry = SimpleNamespace(
            entry_id='entry', data={'name': 'Test', 'manual_lights': ['light.test']},
            options={}, title='Test', async_on_unload=lambda fn: None,
            add_update_listener=lambda fn: lambda: None,
        )
        self.hass = SimpleNamespace(
            state='running',
            states=SimpleNamespace(get=lambda eid: self.state(50)),
            bus=SimpleNamespace(async_listen=lambda event, fn: lambda: None),
            config_entries=FakeConfigEntries(async_forward_entry_setups=AsyncMock()),
        )
        self.hass.config_entries.add(self.entry)
        await self.integration.async_setup_entry(self.hass, self.entry)
        self.data = self.hass.config_entries.async_get_entry('entry').runtime_data
        self.data['pl_override_detection_ready'] = True
        self.expected = {
            'until': 200, 'brightness_pct': 100, 'start_brightness_pct': 20,
            'color_temp_kelvin': 5000, 'start_kelvin': 2500,
        }
        self.data['pl_expected_changes']['light.test'] = self.expected

    def state(self, brightness, user=None, kelvin=3000):
        return SimpleNamespace(state='on', name='Test', attributes={
            'brightness': round(brightness * 255 / 100), 'color_temp_kelvin': kelvin,
        }, context=SimpleNamespace(user_id=user))

    def change(self, old, new):
        for listener in tuple(self.listeners):
            listener(SimpleNamespace(data={'entity_id': 'light.test', 'old_state': old, 'new_state': new}))

    async def test_user_adjustment_during_transition_is_detected(self):
        self.change(self.state(50), self.state(60, user='user'))
        self.assertIn('light.test', self.data['overridden_lights'])

    async def test_intermediate_transition_report_is_not_override(self):
        self.change(self.state(50), self.state(60))
        self.assertFalse(self.data['overridden_lights'])

    async def test_device_adjustment_away_from_target_is_detected(self):
        self.change(self.state(50), self.state(30))
        self.assertIn('light.test', self.data['overridden_lights'])

    async def test_adjustment_after_expected_window_is_detected(self):
        self.expected['until'] = 99
        self.change(self.state(50), self.state(60))
        self.assertIn('light.test', self.data['overridden_lights'])

    async def test_report_while_command_is_in_flight_is_not_judged(self):
        self.expected['in_flight'] = True
        self.change(self.state(50), self.state(30))
        self.assertFalse(self.data['overridden_lights'])

    async def test_user_adjustment_while_command_is_in_flight_is_detected(self):
        self.expected['in_flight'] = True
        self.change(self.state(50), self.state(30, user='user'))
        self.assertIn('light.test', self.data['overridden_lights'])

    async def test_in_flight_flag_is_cleared_when_the_command_returns(self):
        self.runtime.control._compute_phase_with_optional_override = lambda *args: 0.5
        seen = []

        async def call(domain, service, payload, **kwargs):
            seen.append(self.data['pl_expected_changes']['light.test']['in_flight'])

        self.hass.services = SimpleNamespace(async_call=call)
        await self.runtime.control.async_update_lights_for_entry(self.hass, 'entry', force=True)
        self.assertEqual(seen, [True])
        self.assertIs(self.data['pl_expected_changes']['light.test']['in_flight'], False)

    async def test_report_while_turn_on_settles_is_not_judged(self):
        self.expected['settling'] = True
        self.change(self.state(50), self.state(30))
        self.assertFalse(self.data['overridden_lights'])

    async def test_user_adjustment_while_turn_on_settles_is_detected(self):
        self.expected['settling'] = True
        self.change(self.state(50), self.state(30, user='user'))
        self.assertIn('light.test', self.data['overridden_lights'])

    async def test_report_after_the_settling_window_is_judged(self):
        self.expected.update(settling=True, until=99)
        self.change(self.state(50), self.state(30))
        self.assertIn('light.test', self.data['overridden_lights'])

    async def test_only_the_turn_on_command_settles(self):
        self.runtime.control._compute_phase_with_optional_override = lambda *args: 0.5
        self.hass.services = SimpleNamespace(async_call=AsyncMock())
        update = self.runtime.control.async_update_lights_for_entry
        self.integration.async_call_later = lambda hass, delay, fn: (lambda: None)
        self.data['debounce_delay'] = 0
        self.data['pl_expected_changes'].clear()

        # Turning on marks the light; the command that follows consumes the mark.
        self.integration.async_update_lights_for_entry = AsyncMock()
        self.hass.async_create_task = lambda coro: coro.close()
        self.change(SimpleNamespace(state='off', attributes={}), self.state(50))
        self.assertEqual(self.data['pl_turn_on_pending'], {'light.test'})
        await update(self.hass, 'entry', force=True)
        self.assertIs(self.data['pl_expected_changes']['light.test']['settling'], True)
        self.assertFalse(self.data['pl_turn_on_pending'])

        # A later command, outside that window, is an ordinary one.
        self.data['pl_expected_changes']['light.test']['until'] = 0
        await update(self.hass, 'entry', force=True)
        self.assertIs(self.data['pl_expected_changes']['light.test']['settling'], False)

    async def test_turning_off_drops_a_pending_turn_on(self):
        self.integration.async_call_later = lambda hass, delay, fn: (lambda: None)
        self.change(SimpleNamespace(state='off', attributes={}), self.state(50))
        self.change(self.state(50), SimpleNamespace(state='off', attributes={}, context=None))
        self.assertFalse(self.data['pl_turn_on_pending'])

    async def test_repeated_updates_do_not_remove_override_listener(self):
        self.runtime.control._compute_phase_with_optional_override = lambda *args: 0.5
        self.hass.services = SimpleNamespace(async_call=AsyncMock())
        self.data.update(transition=60, update_interval=60)
        for _ in range(3):
            await self.runtime.control.async_update_lights_for_entry(self.hass, 'entry', force=True)
        self.assertEqual(len(self.listeners), 1)
        self.change(self.state(50), self.state(60, user='user'))
        self.assertIn('light.test', self.data['overridden_lights'])


class SchedulingTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = OverrideTests.asyncSetUp
    state = OverrideTests.state

    def scheduled(self):
        """The time and callback of the last periodic update scheduled."""
        call = self.integration.async_track_point_in_utc_time.call_args
        return call.args[2], call.args[1]

    def assert_on_grid(self, when, interval):
        # Updates fall at the entry's offset within the interval, after now.
        offset = self.runtime.package.update_schedule.update_offset('entry', interval)
        slots = (when.timestamp() - offset) / interval
        self.assertAlmostEqual(slots, round(slots), places=6)
        lead = (when - datetime.now(timezone.utc)).total_seconds()
        self.assertTrue(0 < lead <= interval, lead)

    async def test_timer_runs_without_sensor_entities(self):
        when, fire = self.scheduled()
        self.assert_on_grid(when, 300)
        update = AsyncMock()
        self.integration.async_update_lights_for_entry = update
        await fire(when)
        update.assert_awaited_once_with(self.hass, 'entry')
        # The next update is one interval later, even if the timer fired early.
        next_when, _ = self.scheduled()
        self.assertEqual((next_when - when).total_seconds(), 300)

    async def test_number_changes_reschedule_exact_interval(self):
        number = self.runtime.package.number.PeriodicLightsUpdateIntervalNumber(self.hass, 'entry', 'Test')
        timer = self.integration.async_track_point_in_utc_time
        for interval in (10, 90):
            old_cancel = timer.return_value
            old_cancel.reset_mock()
            await number.async_set_native_value(interval)
            old_cancel.assert_called_once_with()
            self.assert_on_grid(self.scheduled()[0], interval)

    async def test_restored_interval_reschedules_timer(self):
        number = self.runtime.package.number.PeriodicLightsUpdateIntervalNumber(self.hass, 'entry', 'Test')
        number.async_get_last_state = AsyncMock(return_value=SimpleNamespace(state='90'))
        await number.async_added_to_hass()
        self.assert_on_grid(self.scheduled()[0], 90)

    async def test_unload_cancels_timer(self):
        cancel = self.integration.async_track_point_in_utc_time.return_value
        self.hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)
        await self.integration.async_unload_entry(self.hass, self.entry)
        cancel.assert_called_once_with()

    async def test_update_after_unload_sends_nothing(self):
        # Home Assistant drops runtime_data once the unload succeeds.
        self.hass.config_entries.unload('entry')
        self.hass.services = SimpleNamespace(async_call=AsyncMock())
        await self.runtime.control.async_update_lights_for_entry(self.hass, 'entry', force=True)
        self.hass.services.async_call.assert_not_awaited()


class AreaSelectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_explicit_entity_area_overrides_device_area(self):
        runtime = load_runtime()
        flow = runtime.package.light_selection
        entities = {
            name: SimpleNamespace(entity_id=name, domain='light', area_id=area,
                                  device_id='device', hidden_by=hidden)
            for name, area, hidden in (
                ('light.inherited', None, None),
                ('light.explicit', 'kitchen', None),
                ('light.other_room', 'bedroom', None),
                ('light.hidden', None, 'user'),
            )
        }
        flow.er.async_get.return_value = SimpleNamespace(entities=entities)
        flow.dr.async_get.return_value = SimpleNamespace(async_get={
            'device': SimpleNamespace(area_id='kitchen'),
        }.get)

        def selected(area_id, **options):
            rules = flow.SelectionRules.from_values(area_ids=[area_id], **options)
            return flow.async_get_selected_lights(None, rules)

        self.assertEqual(selected('kitchen'),
                         ['light.explicit', 'light.inherited'])
        self.assertEqual(selected('bedroom'),
                         ['light.other_room'])
        self.assertEqual(selected('kitchen', include_hidden=True),
                         ['light.explicit', 'light.hidden', 'light.inherited'])
