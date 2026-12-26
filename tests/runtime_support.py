"""Load production modules with a minimal Home Assistant boundary for unit tests."""
import importlib.util
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

class FakeConfigEntries:
    """Stand-in for hass.config_entries holding entries and their runtime_data."""

    def __init__(self, runtime=None, **attrs):
        self._entries = {}
        for entry_id, data in (runtime or {}).items():
            self.set_runtime(entry_id, data)
        self.__dict__.update(attrs)

    def add(self, entry):
        if not hasattr(entry, 'domain'):
            entry.domain = 'periodic_lights'
        self._entries[entry.entry_id] = entry
        return entry

    def set_runtime(self, entry_id, data):
        """Assign runtime_data, as a (re)load of the entry would."""
        entry = self._entries.setdefault(
            entry_id, SimpleNamespace(entry_id=entry_id, domain='periodic_lights')
        )
        entry.runtime_data = data

    def unload(self, entry_id):
        """Drop runtime_data, as Home Assistant does after a successful unload."""
        entry = self._entries.get(entry_id)
        if entry is not None and hasattr(entry, 'runtime_data'):
            del entry.runtime_data

    def async_get_entry(self, entry_id):
        return self._entries.get(entry_id)

    def async_entries(self, domain=None):
        """Return entries for one domain, as Home Assistant does."""
        return [
            entry for entry in self._entries.values()
            if domain is None or entry.domain == domain
        ]


ROOT = Path(__file__).resolve().parents[1] / 'custom_components' / 'periodic_lights'


def load_runtime():
    modules = {}
    def module(name, **attrs):
        result = ModuleType(name)
        result.__dict__.update(attrs)
        modules[name] = result
        if '.' in name:
            parent, child = name.rsplit('.', 1)
            if parent in modules:
                setattr(modules[parent], child, result)
        return result

    module('homeassistant')
    module('homeassistant.components')
    module('homeassistant.components.logbook', async_log_entry=Mock())
    class Entity:
        def __init__(self, *args):
            pass
        async def async_added_to_hass(self):
            pass
        def async_on_remove(self, fn):
            pass
        def async_write_ha_state(self):
            pass
    class RestoreEntity:
        async def async_added_to_hass(self):
            pass
        async def async_get_last_extra_data(self):
            return None
    module('homeassistant.components.image', ImageEntity=Entity)
    module('homeassistant.components.sensor', SensorEntity=Entity, SensorDeviceClass=SimpleNamespace(ENUM='enum'))
    module('homeassistant.components.switch', SwitchEntity=Entity, SwitchDeviceClass=SimpleNamespace(SWITCH='switch'))
    module('homeassistant.components.select', SelectEntity=Entity)
    module('homeassistant.components.button', ButtonEntity=Entity)
    module('homeassistant.components.time', TimeEntity=Entity)
    module('homeassistant.components.number', NumberEntity=Entity, NumberMode=SimpleNamespace(BOX='box'))
    module('homeassistant.helpers.entity', Entity=Entity, DeviceInfo=dict, EntityCategory=SimpleNamespace(DIAGNOSTIC='diagnostic'))
    module('homeassistant.helpers.entity_platform', AddEntitiesCallback=object)
    module('homeassistant.helpers.restore_state', RestoreEntity=RestoreEntity, ExtraStoredData=object,
           RestoredExtraData=lambda data: SimpleNamespace(as_dict=lambda: data))
    core_state = SimpleNamespace(running='running', starting='starting')
    module('homeassistant.core', Context=lambda: SimpleNamespace(user_id=None), HomeAssistant=object, CALLBACK_TYPE=object,
           callback=lambda fn: fn, CoreState=core_state, Event=object)

    def async_at_started(hass, at_start_cb):
        """Run now when started; otherwise park the callback for the test to fire."""
        if getattr(hass, 'state', core_state.running) == core_state.running:
            at_start_cb(hass)
            return lambda: None
        pending = hass.__dict__.setdefault('at_started', [])
        pending.append(at_start_cb)
        return lambda: pending.remove(at_start_cb) if at_start_cb in pending else None

    module('homeassistant.helpers.start', async_at_started=async_at_started)
    class ConfigFlow:
        def __init_subclass__(cls, **kwargs):
            pass
    module('homeassistant.config_entries', ConfigEntry=object, ConfigFlow=ConfigFlow, OptionsFlow=object, SOURCE_USER='user')
    module('homeassistant.data_entry_flow', FlowResultType=SimpleNamespace(FORM='form', CREATE_ENTRY='create_entry', ABORT='abort'))
    # Schemas are built at import; the live suite checks their behavior.
    module('voluptuous', Invalid=type('Invalid', (Exception,), {}), Schema=Mock(), Required=Mock(),
           Optional=Mock(), All=Mock(), Any=Mock(), Coerce=Mock(), Range=Mock(), In=Mock(),
           Strip=Mock(), Length=Mock())
    module('homeassistant.components.websocket_api', websocket_command=lambda schema: lambda fn: fn,
           async_register_command=Mock(), ActiveConnection=object, ERR_NOT_FOUND='not_found',
           require_admin=lambda fn: fn, async_response=lambda fn: fn, event_message=Mock())
    module('homeassistant.exceptions', HomeAssistantError=type('HomeAssistantError', (Exception,), {}))
    module('homeassistant.const', EVENT_HOMEASSISTANT_STARTED='started', EVENT_CALL_SERVICE='call_service')
    module('homeassistant.helpers')
    module('homeassistant.helpers.selector', selector=lambda config: config)
    module('homeassistant.helpers.config_validation', config_entry_only_config_schema=Mock(),
           date=Mock(), time=Mock(), datetime=Mock(), entity_id=Mock(), boolean=Mock())
    module('homeassistant.helpers.sun', get_astral_observer=Mock())
    module('homeassistant.components.http', StaticPathConfig=Mock())
    module('homeassistant.loader', async_get_integration=AsyncMock())
    module('homeassistant.helpers.device_registry', async_get=Mock(), EVENT_DEVICE_REGISTRY_UPDATED='device_registry_updated')
    module('homeassistant.helpers.entity_registry', async_get=Mock(), async_entries_for_config_entry=Mock(return_value=[]),
           EVENT_ENTITY_REGISTRY_UPDATED='entity_registry_updated')
    module('homeassistant.helpers.dispatcher', async_dispatcher_send=Mock(), async_dispatcher_connect=Mock())
    module('homeassistant.helpers.event', async_call_later=Mock(), async_track_state_change_event=Mock(), async_track_time_interval=Mock(),
           async_track_point_in_utc_time=Mock())
    module('homeassistant.helpers.typing', ConfigType=dict)
    module('homeassistant.util')
    # One white for every temperature; the live suite uses the real conversion.
    module('homeassistant.util.color', color_temperature_to_hs=lambda kelvin: (28.0, 40.0),
           color_hs_to_xy=lambda hue, saturation: (0.40, 0.38))
    module('homeassistant.util.dt', utcnow=lambda: datetime.now(timezone.utc), as_local=lambda dt: dt,
           now=lambda: datetime.now(timezone.utc),
           start_of_local_day=lambda day: datetime(day.year, day.month, day.day, tzinfo=timezone.utc),
           utc_from_timestamp=lambda ts: datetime.fromtimestamp(ts, timezone.utc),
           parse_datetime=lambda value: datetime.fromisoformat(value))
    package = module('review_periodic_lights', __path__=[str(ROOT)])
    with patch.dict(sys.modules, modules):
        for name in ('const', 'runtime', 'update_schedule', 'entity', 'curve_math', 'light_state', 'turn_on_level', 'solar_curve', 'temperature_curve', 'curve_model', 'boost', 'light_control', 'boost_control', 'simulation', 'live_preview', 'temperature_entities', 'settings_apply', 'websocket', 'panel', 'number', 'light_selection', 'config_flow', 'sensor', 'switch', 'select', 'time', 'button', 'preview', 'image'):
            spec = importlib.util.spec_from_file_location(f'{package.__name__}.{name}', ROOT / f'{name}.py')
            loaded = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = loaded
            spec.loader.exec_module(loaded)
            setattr(package, name, loaded)
        spec = importlib.util.spec_from_file_location(package.__name__, ROOT / '__init__.py', submodule_search_locations=[str(ROOT)])
        package.__spec__ = spec
        package.__package__ = package.__name__
        spec.loader.exec_module(package)
    return SimpleNamespace(package=package, control=package.light_control, modules=modules)
