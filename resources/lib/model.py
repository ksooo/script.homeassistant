"""Registry and state cache mirroring the parts of Home Assistant the
dashboard is built from.

Everything here is filled at runtime and kept current by subscriptions, so a
change made in Home Assistant shows up in Kodi without a restart.
"""

import threading

from .ha.client import NotConnected

# Bus events Home Assistant fires when a registry changes. There is no
# dedicated subscribe command for the registries, so the affected one is
# fetched again when its event arrives.
_REGISTRY_EVENTS = {
    "entity_registry_updated": "entities",
    "device_registry_updated": "devices",
    "area_registry_updated": "areas",
    "floor_registry_updated": "floors",
}

# Entities Home Assistant keeps out of its dashboards.
_HIDDEN_CATEGORIES = ("config", "diagnostic")

_RELOAD_DELAY = 1.0


class Entity:
    __slots__ = ("entity_id", "domain", "name", "area_id", "device_id",
                 "device_class", "entity_category", "hidden", "disabled", "platform",
                 "translation_key", "unique_id", "options")

    def __init__(self, entry):
        self.entity_id = entry["entity_id"]
        self.domain = self.entity_id.split(".", 1)[0]
        # An empty name of its own is a name all the same: the entity goes by
        # its device's, as entry.name ?? original_name has it in the frontend.
        name = entry.get("name")
        self.name = name if name is not None else entry.get("original_name") or ""
        self.area_id = entry.get("area_id")
        self.device_id = entry.get("device_id")
        self.device_class = entry.get("device_class") or entry.get("original_device_class")
        self.entity_category = entry.get("entity_category")
        self.hidden = bool(entry.get("hidden_by"))
        self.disabled = bool(entry.get("disabled_by"))
        self.platform = entry.get("platform", "")
        self.translation_key = entry.get("translation_key") or ""
        self.unique_id = entry.get("unique_id") or ""
        # Per-integration settings. Home Assistant keeps things here that are
        # neither state nor attribute, such as which rooms a vacuum has mapped.
        self.options = entry.get("options") or {}


class State:
    __slots__ = ("entity_id", "domain", "state", "attributes", "last_changed",
                 "last_updated")

    def __init__(self, payload):
        self.entity_id = payload["entity_id"]
        self.domain = self.entity_id.split(".", 1)[0]
        self.state = payload.get("state", "unknown")
        self.attributes = payload.get("attributes") or {}
        self.last_changed = payload.get("last_changed", "")
        self.last_updated = payload.get("last_updated", "")

    @property
    def name(self):
        return self.attributes.get("friendly_name", "")

    @property
    def device_class(self):
        return self.attributes.get("device_class")

    @property
    def available(self):
        return self.state not in ("unavailable", "unknown")


class Store:
    def __init__(self, log=None, language="en"):
        self._log = log or (lambda message, level=0: None)
        self._language = language
        self.language = language
        self._lock = threading.RLock()
        self._reload_timer = None
        # Entities that changed while a fetch was in flight, so the events that
        # arrived meanwhile are not thrown away with the old snapshot. None
        # while nothing is being fetched.
        self._settling = None

        self.entities = {}
        self.devices = {}
        self.areas = {}
        self.floors = {}
        self.states = {}
        self.home = {}
        self.energy = {}
        self.config = {}
        self.icon_translations = {}
        self.translations = {}
        # How the user has Home Assistant write numbers, from their profile:
        # "decimal_comma", "comma_decimal" and so on, or "language".
        self.number_format = ""
        # How Home Assistant can show each camera: "hls", "web_rtc" or both.
        self.camera_streams = {}
        # Cameras given a stream URL of their own, set by whoever plays them.
        self.cameras_with_own_url = set()

        self.on_states_changed = None
        self.on_structure_changed = None

    # -- loading ---------------------------------------------------------

    def load(self, client):
        """Fetch the whole picture, then swap it in under the lock.

        Nothing is fetched while the lock is held, and that is the point. The
        reader thread takes this lock to file a state change, and a command
        waits for the reader thread to hand it its answer - so a command issued
        under the lock waits on a thread that is waiting for the lock, and both
        stand there until the command times out thirty seconds later.
        """
        with self._lock:
            self._settling = set()
        try:
            # Sent together and waited for once: over Nabu Casa every round
            # trip costs about a tenth of a second.
            (config, entities, devices, areas, floors, states, energy, icons,
             entity_texts, component_texts, profile) = client.command_many([
                 ("get_config", {}),
                 ("config/entity_registry/list", {}),
                 ("config/device_registry/list", {}),
                 ("config/area_registry/list", {}),
                 ("config/floor_registry/list", {}),
                 ("get_states", {}),
                 ("energy/get_prefs", {}),
                 # Integrations ship their own entity icons; without these a
                 # Reolink floodlight would get the generic lamp instead of
                 # its spotlight.
                 ("frontend/get_icons", {"category": "entity"}),
                 ("frontend/get_translations",
                  {"language": self._language, "category": "entity"}),
                 ("frontend/get_translations",
                  {"language": self._language, "category": "entity_component"}),
                 ("frontend/get_user_data", {"key": "language"}),
             ])
            for answer in (config, entities, devices, areas, floors, states):
                if isinstance(answer, Exception):
                    raise answer
            config = config or {}
            registries = _registries_from(entities, devices, areas, floors)
            states = {payload["entity_id"]: State(payload) for payload in states}
            energy = self._optional(energy, "energy preferences") or {}
            number_format = ((self._optional(profile, "user profile") or {})
                             .get("value") or {}).get("number_format") or ""
            icons = (self._optional(icons, "icon translations") or {}).get("resources", {})
            translations = self._kept_translations(
                (("entity", entity_texts), ("entity_component", component_texts)))
            camera_streams = self._fetch_camera_streams(client, states)
        except Exception:
            with self._lock:
                self._settling = None
            raise

        with self._lock:
            self.config = config
            self._apply_registries(registries)
            self.states = _settled(states, self.states, self._settling)
            self.energy = energy
            self.number_format = number_format
            self.icon_translations = icons
            self.translations = translations
            self.camera_streams = camera_streams
            self._settling = None

    def _fetch_camera_streams(self, client, states):
        """Ask Home Assistant how it can show each camera.

        A camera that cannot be asked is left out of the answer.
        """
        cameras = [entity_id for entity_id, state in states.items()
                   if state.domain == "camera"]
        try:
            answers = client.command_many([("camera/capabilities", {"entity_id": entity_id})
                                           for entity_id in cameras])
        except Exception as error:
            self._log("camera capabilities unavailable: %s" % error, 2)
            return {}
        streams = {}
        for entity_id, answer in zip(cameras, answers):
            if isinstance(answer, Exception):
                self._log("camera capabilities unavailable for %s: %s" % (entity_id, answer), 2)
                continue
            streams[entity_id] = set((answer or {}).get("frontend_stream_types") or ())
        return streams

    def _optional(self, answer, what):
        """The answer, or None and a log line where it is an error: the
        dashboard does without it."""
        if isinstance(answer, Exception):
            self._log("%s unavailable: %s" % (what, answer), 2)
            return None
        return answer

    def _kept_translations(self, answers):
        """Home Assistant's wording for the values in an option list: a sound
        field, a preset, a select's options - and, for the details dialog,
        for attributes and device classes.

        Only the keys that carry a value or such a name are kept - well under
        half of them - and a raw value reads well enough that a failure here
        is worth no more than a log line.
        """
        translations = {}
        for category, answer in answers:
            resources = (self._optional(answer, "%s translations" % category)
                         or {}).get("resources", {})
            translations.update({key: text for key, text in resources.items()
                                 if ".state." in key or _names_a_kind(key)})
        return translations

    def _apply_registries(self, registries):
        """Install fetched registries. Under the lock, like every other write."""
        self.entities, self.devices, self.areas, self.floors = registries

    def subscribe(self, client):
        """Attach all subscriptions that keep the cache current."""
        subscriptions = [(self._on_state_changed, "subscribe_events",
                          {"event_type": "state_changed"})]
        subscriptions += [(self._make_registry_handler(client), "subscribe_events",
                           {"event_type": event_type}) for event_type in _REGISTRY_EVENTS]
        subscriptions.append((self._on_system_data, "frontend/subscribe_system_data",
                              {"key": "home"}))
        client.subscribe_many(subscriptions)

    # -- subscription handlers -------------------------------------------

    def _on_state_changed(self, event):
        data = event.get("data") or {}
        entity_id = data.get("entity_id")
        if not entity_id:
            return
        new_state = data.get("new_state")
        with self._lock:
            if new_state is None:
                self.states.pop(entity_id, None)
            else:
                self.states[entity_id] = State(new_state)
            if self._settling is not None:
                self._settling.add(entity_id)
        if self.on_states_changed:
            self.on_states_changed([entity_id])

    def _on_system_data(self, event):
        with self._lock:
            self.home = (event or {}).get("value") or {}
        self._notify_structure()

    def _make_registry_handler(self, client):
        def handler(_event):
            self._schedule_reload(client)
        return handler

    def _schedule_reload(self, client):
        with self._lock:
            if self._reload_timer is not None:
                self._reload_timer.cancel()
            self._reload_timer = threading.Timer(_RELOAD_DELAY, self._reload, [client])
            self._reload_timer.daemon = True
            self._reload_timer.start()

    def _reload(self, client):
        try:
            registries = _registries(client)
        except NotConnected as error:
            # The connection went while the reload was under way, most often
            # because the window was closed. A new one fetches everything.
            self._log("registry reload dropped: %s" % error)
            return
        except Exception as error:
            self._log("registry reload failed: %s" % error, 3)
            return
        with self._lock:
            self._apply_registries(registries)
        self._notify_structure()

    def _notify_structure(self):
        if self.on_structure_changed:
            self.on_structure_changed()

    def cancel_pending_reload(self):
        with self._lock:
            if self._reload_timer is not None:
                self._reload_timer.cancel()
                self._reload_timer = None

    # -- lookups ---------------------------------------------------------

    @property
    def unit_of_temperature(self):
        return (self.config.get("unit_system") or {}).get("temperature", "\u00b0C")

    def area_of(self, entity_id):
        entity = self.entities.get(entity_id)
        if entity is None:
            return None
        if entity.area_id:
            return entity.area_id
        device = self.devices.get(entity.device_id) if entity.device_id else None
        if device is None:
            return None
        # A child device without a room of its own is in its parent's, as
        # getDeviceAreaId has it.
        if not device.get("area_id") and device.get("parent_device_id"):
            device = self.devices.get(device["parent_device_id"]) or device
        return device.get("area_id")

    def floor_of(self, area_id):
        area = self.areas.get(area_id)
        return area.get("floor_id") if area else None

    def name_of(self, entity_id):
        entity = self.entities.get(entity_id)
        if entity is not None and entity.name:
            return entity.name
        state = self.states.get(entity_id)
        if state is not None and state.name:
            return state.name
        return entity_id

    def icon_translation(self, entity_id, state):
        """The icon an integration declares for this entity, if any."""
        entity = self.entities.get(entity_id)
        if entity is None or not entity.translation_key:
            return ""
        entry = ((self.icon_translations.get(entity.platform) or {})
                 .get(entity.domain, {}).get(entity.translation_key))
        if not entry:
            return ""
        return (entry.get("state") or {}).get(state) or entry.get("default", "")

    def device_name(self, device_id):
        device = self.devices.get(device_id)
        if device is None:
            return ""
        return device.get("name_by_user") or device.get("name") or ""

    def display_name_of(self, entity_id):
        """The name as Home Assistant writes it where nothing else names the device.

        Home Assistant puts the device in front - "gasleser Realtime Gas Flow" -
        unless the entity carries a name of its own, and it has already made
        that decision in friendly_name. Under a device heading the short
        :meth:`name_of` is what belongs there instead.
        """
        state = self.states.get(entity_id)
        if state is not None and state.name:
            return state.name
        return self.name_of(entity_id)

    def maintenance_name_of(self, entity_id):
        """The name Home Assistant's maintenance view gives a tile: a battery
        is named after its device, a problem sensor after device and entity,
        and an entity without a device after itself."""
        entity = self.entities.get(entity_id)
        device = self.device_name(entity.device_id) if entity and entity.device_id else ""
        if not device:
            return self.name_of(entity_id)
        if self.device_class_of(entity_id) != "problem" or not entity.name:
            return device
        return "%s %s" % (device, entity.name)

    def name_with_device(self, entity_id):
        """The name with its device in front, for where nothing around it
        names the device - as Home Assistant writes a friendly name, unless
        the name already starts with the device."""
        name = self.display_name_of(entity_id)
        entity = self.entities.get(entity_id)
        device = self.device_name(entity.device_id) if entity and entity.device_id else ""
        if device and not name.startswith(device):
            return "%s %s" % (device, name)
        return name

    def display_precision(self, entity_id):
        """The decimals a sensor is shown with, set by the user or suggested
        by its integration; None where neither is."""
        entity = self.entities.get(entity_id)
        if entity is None or entity.domain != "sensor":
            return None
        options = entity.options.get("sensor") or {}
        for key in ("display_precision", "suggested_display_precision"):
            if options.get(key) is not None:
                return int(options[key])
        return None

    def device_class_of(self, entity_id):
        state = self.states.get(entity_id)
        if state is not None and state.device_class:
            return state.device_class
        entity = self.entities.get(entity_id)
        return entity.device_class if entity is not None else None

    def is_visible(self, entity_id, include_diagnostic=False, any_category=False):
        """Whether Home Assistant would place this entity on a dashboard.

        Diagnostic entities are the ones carrying battery and problem state,
        so the maintenance summary asks for them explicitly - and takes config
        ones too, as Home Assistant's maintenance view filters on no category.
        """
        entity = self.entities.get(entity_id)
        if entity is None:
            # Entities without a registry entry (YAML templates, groups) are
            # shown as long as they have a state.
            return entity_id in self.states
        if entity.hidden or entity.disabled:
            return False
        if entity.entity_category in _HIDDEN_CATEGORIES and not any_category:
            if not (include_diagnostic and entity.entity_category == "diagnostic"):
                return False
        return entity_id in self.states

    def entities_in_area(self, area_id):
        result = []
        for entity_id in self.states:
            if self.area_of(entity_id) == area_id and self.is_visible(entity_id):
                result.append(entity_id)
        return result

    def sorted_floors(self):
        """Floors in registry order, which is the order Home Assistant shows.

        Sorting by level looks tempting but puts a floor like "Draussen" in
        the middle, because it shares its level with an indoor floor.
        """
        return list(self.floors.values())

    def areas_on_floor(self, floor_id):
        """Rooms of a floor, in registry order - the order Home Assistant shows."""
        return [area for area in self.areas.values()
                if area.get("floor_id") == floor_id]

    def areas_without_floor(self):
        return [area for area in self.areas.values() if not area.get("floor_id")]



def _names_a_kind(key):
    """An attribute's name, or a device class's: what the details dialog
    words its rows with."""
    return key.endswith(".name") and (".state_attributes." in key
                                      or ".entity_component." in key)

def _registries(client):
    """The four registries, fetched but not yet installed."""
    answers = client.command_many([("config/%s_registry/list" % name, {})
                                   for name in ("entity", "device", "area", "floor")])
    for answer in answers:
        if isinstance(answer, Exception):
            raise answer
    return _registries_from(*answers)


def _registries_from(entities, devices, areas, floors):
    return (
        {entry["entity_id"]: Entity(entry) for entry in entities},
        {entry["id"]: entry for entry in devices},
        {entry["area_id"]: entry for entry in areas},
        {entry["floor_id"]: entry for entry in floors},
    )


def _settled(snapshot, live, touched):
    """The snapshot, with whatever changed while it was in flight kept.

    A state that arrived as an event during the fetch is newer than the
    snapshot, and would otherwise go out with the old dictionary. The old code
    could not lose one: it held the lock, so the events queued up behind it.
    This one lets them through and puts them back afterwards.
    """
    for entity_id in touched or ():
        if entity_id in live:
            snapshot[entity_id] = live[entity_id]
        else:
            snapshot.pop(entity_id, None)
    return snapshot
