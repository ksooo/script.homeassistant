"""Reconstruction of the Home Assistant "Home" dashboard.

Home is not a Lovelace dashboard: ``get_panels`` reports it as a panel of its
own, ``component_name: "home"``, with a panel each for its summaries. It has
no views, no cards and no configuration to fetch - not even the strategy
declaration a generated Lovelace dashboard would carry. What Home Assistant
does store is the input the panel works from: the favourites and shortcuts
under ``frontend/get_system_data`` key ``home``, plus the registries. Those
are read live; only the rules deciding which entity belongs to which summary
live here, because Home Assistant does not expose them.
"""

from . import actions, formatting

FAVOURITES = "favourites"
SUMMARY = "summary"
AREA = "area"

# Which entities each summary shortcut collects. Domains match on the entity
# domain, classes on the device class, both taken from the live state where
# available. Keep in sync with Home Assistant's frontend when its summaries
# change - this is the one part that does not follow along by itself.
_SUMMARY_DOMAINS = {
    "light": ("light",),
    "climate": ("climate", "water_heater", "humidifier", "fan"),
    "security": ("lock", "alarm_control_panel", "camera"),
    "media_players": ("media_player",),
    "weather": ("weather", "sun"),
}

_SUMMARY_CLASSES = {
    # None stands for a cover without a device class, which Home Assistant
    # counts in as "none".
    "climate": {
        "cover": ("awning", "blind", "curtain", "shade", "shutter", "window", None),
        "binary_sensor": ("window",),
    },
    "security": {
        "cover": ("garage", "door", "gate", "window"),
        "binary_sensor": ("door", "window", "garage_door", "opening", "lock",
                          "carbon_monoxide", "gas", "glass_break", "moisture",
                          "safety", "smoke", "tamper"),
    },
}

# What Home Assistant's other devices view leaves out: OTHER_DEVICES_FILTERS.
_OTHER_DEVICES_HIDDEN_PLATFORMS = ("automation", "script", "hassio", "backup",
                                   "mobile_app", "zone", "person")
_OTHER_DEVICES_HIDDEN_DOMAINS = ("ai_task", "automation", "configurator",
                                 "device_tracker", "event", "geo_location", "notify",
                                 "persistent_notification", "script", "sun", "tag",
                                 "todo", "zone", "assist_satellite", "conversation",
                                 "stt", "tts")

# What Home Assistant's maintenance view holds: the battery of every device
# that runs on one, at any level and when it cannot be reached, and every
# problem sensor, whatever it reports.
_MAINTENANCE_CLASSES = {
    "binary_sensor": ("battery", "problem"),
    "sensor": ("battery",),
}


class Group:
    """Entities under one heading. An empty title means no heading is drawn."""

    __slots__ = ("title", "entity_ids")

    def __init__(self, title, entity_ids):
        self.title = title
        self.entity_ids = entity_ids


class Section:
    __slots__ = ("key", "kind", "title", "subtitle", "entity_ids", "area_id",
                 "groups")

    def __init__(self, key, kind, title, entity_ids, subtitle="", area_id=None,
                 groups=None):
        self.key = key
        self.kind = kind
        self.title = title
        self.subtitle = subtitle
        self.entity_ids = entity_ids
        self.area_id = area_id
        self.groups = groups or [Group("", entity_ids)]

    def __len__(self):
        return len(self.entity_ids)


class Options:
    def __init__(self, favourites=True, summaries=True, areas=True,
                 hide_empty_areas=False):
        self.favourites = favourites
        self.summaries = summaries
        self.areas = areas
        self.hide_empty_areas = hide_empty_areas


def build(store, options=None, translate=None):
    """Return the dashboard sections in the order Home Assistant shows them."""
    options = options or Options()
    label = translate or (lambda key: key)
    sections = []

    if options.favourites:
        favourites = [entity_id for entity_id in store.home.get("favorite_entities") or []
                      if entity_id in store.states]
        if favourites:
            # Kept in the order Home Assistant holds them: that order is the
            # user's own, and grouping would throw it away.
            sections.append(Section(FAVOURITES, FAVOURITES,
                                    label("favourites"), favourites))

    if options.summaries:
        for shortcut in store.home.get("shortcuts") or []:
            # Summaries only. Home Assistant lets a shortcut be added by hand
            # as well; what such an entry looks like has not been examined, so
            # it is passed over rather than guessed at.
            if shortcut.get("type") != "summary" or shortcut.get("hidden"):
                continue
            key = shortcut.get("key", "")
            entity_ids = _summary_entities(store, key)
            if _has_content(store, key, entity_ids):
                sections.append(_by_room(store, key, SUMMARY, label(key),
                                         entity_ids, label))

    if options.areas:
        sections.extend(_area_sections(store, options, label))
        devices = _other_devices_section(store, label)
        if devices is not None:
            sections.append(devices)

    return sections


def _has_content(store, key, entity_ids):
    """Whether Home Assistant's overview shows the summary at all: weather
    needs a weather entity, energy a grid source, the rest anything to list."""
    if key == "weather":
        return any(entity_id.startswith("weather.") for entity_id in entity_ids)
    if key == "energy":
        return any(source.get("type") == "grid" and source.get("stat_energy_from")
                   for source in store.energy.get("energy_sources") or [])
    return bool(entity_ids)


def _by_room(store, key, kind, title, entity_ids, label):
    """A section that spans the house, grouped under its rooms.

    Rooms come in the order the floors and areas are listed, so the headings
    run in step with the section list rather than alphabetically.
    """
    by_area = {}
    without = []
    for entity_id in entity_ids:
        area_id = store.area_of(entity_id)
        if area_id:
            by_area.setdefault(area_id, []).append(entity_id)
        else:
            without.append(entity_id)

    def name(entity_id):
        return row_name(store, kind, key, entity_id)

    groups = []
    for heading, area_id in room_headings(store):
        members = by_area.get(area_id)
        if members:
            groups.append(Group(heading, _sorted(store, members, name)))
    if without:
        groups.append(Group(label("no_room"), _sorted(store, without, name)))

    ordered = [entity_id for group in groups for entity_id in group.entity_ids]
    return Section(key, kind, title, ordered, groups=groups)


def row_name(store, kind, key, entity_id):
    """What a row is called. Under a device heading the device is already
    named; everywhere else the row carries the composed name, the way Home
    Assistant shows it."""
    if kind == AREA:
        return store.name_of(entity_id)
    if key == "maintenance":
        return store.maintenance_name_of(entity_id)
    return store.display_name_of(entity_id)


def room_headings(store):
    """(heading, area id) for every room, floors in registry order.

    The floor rides along in the heading rather than as a level of its own -
    a Kodi list is flat, and a second kind of heading row would only be one
    more thing the selection has to step over.
    """
    headings = []
    for floor in store.sorted_floors():
        for area in store.areas_on_floor(floor["floor_id"]):
            headings.append(("%s  -  %s" % (floor.get("name", ""),
                                            area.get("name", "")),
                             area["area_id"]))
    for area in store.areas_without_floor():
        headings.append((area.get("name", ""), area["area_id"]))
    return headings


# Below this a battery counts as low, as on Home Assistant's summary card.
_LOW_BATTERY = 20


def status(store, key, tr):
    """The line Home Assistant's summary card writes under a summary: what is
    on, open or wanting attention, or that all is well. "" where it writes
    none.
    """
    if key == "climate":
        return _temperature_range(store)
    entity_ids = _summary_entities(store, key)
    if key == "light":
        on = [entity_id for entity_id in _without_listed_groups(store, entity_ids)
              if store.states[entity_id].state == "on"]
        return tr("summary_lights_on") % len(on) if on else tr("summary_lights_off")
    if key == "security":
        return _security_status(store, entity_ids, tr)
    if key == "media_players":
        playing = sum(1 for entity_id in entity_ids
                      if store.states[entity_id].state == "playing")
        if not playing:
            return tr("summary_not_playing")
        return _counted(tr, playing, "summary_playing_one", "summary_playing")
    if key == "maintenance":
        return _maintenance_status(store, entity_ids, tr)
    return ""


def _counted(tr, count, one, many):
    return tr(one) if count == 1 else tr(many) % count


def _without_listed_groups(store, entity_ids):
    """Leave out a group whose members are listed themselves, so a lamp is
    not counted twice: filterGroupsWithListedMembers."""
    listed = set(entity_ids)

    def has_listed_member(group_id):
        seen, queue = {group_id}, [group_id]
        while queue:
            state = store.states.get(queue.pop(0))
            for member in (state.attributes.get("entity_id") if state else None) or []:
                if member in listed:
                    return True
                if member not in seen:
                    seen.add(member)
                    queue.append(member)
        return False

    return [entity_id for entity_id in entity_ids if not has_listed_member(entity_id)]


def _temperature_range(store):
    values = []
    for area in store.areas.values():
        state = store.states.get(area.get("temperature_entity_id") or "")
        try:
            values.append(float(state.state))
        except (AttributeError, ValueError):
            continue
    if not values:
        return ""
    low, high = (formatting.localised(store, "%.1f" % value)
                 for value in (min(values), max(values)))
    return "%s°" % low if low == high else "%s - %s°" % (low, high)


def _security_status(store, entity_ids, tr):
    locks = [entity_id for entity_id in entity_ids if entity_id.startswith("lock.")]
    alarms = [entity_id for entity_id in entity_ids
              if entity_id.startswith("alarm_control_panel.")]
    if not locks and not alarms:
        return ""
    unlocked = sum(1 for entity_id in locks
                   if store.states[entity_id].state in ("unlocked", "jammed", "open"))
    if unlocked:
        return tr("summary_locks_unlocked") % unlocked
    disarmed = sum(1 for entity_id in alarms
                   if store.states[entity_id].state == "disarmed")
    if disarmed:
        return tr("summary_alarms_disarmed") % disarmed
    return tr("summary_secure")


def _maintenance_status(store, entity_ids, tr):
    low = problems = unavailable = 0
    for entity_id in entity_ids:
        state = store.states[entity_id]
        device_class = store.device_class_of(entity_id)
        if state.state == "unavailable":
            unavailable += 1
        if state.domain == "binary_sensor":
            if state.state == "on":
                if device_class == "battery":
                    low += 1
                elif device_class == "problem":
                    problems += 1
        elif _is_low_battery(store, entity_id, state):
            low += 1
    parts = []
    if low:
        parts.append(_counted(tr, low, "summary_low_battery", "summary_low_batteries"))
    if problems:
        parts.append(_counted(tr, problems, "summary_problem", "summary_problems"))
    if unavailable:
        parts.append(_counted(tr, unavailable, "summary_unavailable_device",
                              "summary_unavailable_devices"))
    return ", ".join(parts) if parts else tr("summary_all_good")


def _is_low_battery(store, entity_id, state):
    """At or below the threshold and not on the charger. Whether it charges
    is the first battery_charging entity of the same device."""
    try:
        if float(state.state) > _LOW_BATTERY:
            return False
    except ValueError:
        return False
    entity = store.entities.get(entity_id)
    if entity is None or not entity.device_id:
        return True
    for other_id, other in store.entities.items():
        if (other.device_id == entity.device_id and other_id in store.states
                and store.states[other_id].attributes.get("device_class")
                == "battery_charging"):
            return store.states[other_id].state != "on"
    return True


def _summary_entities(store, key):
    if key == "maintenance":
        return _sorted(store, _maintenance_entities(store))
    if key == "energy":
        return _energy_entities(store)

    domains = _SUMMARY_DOMAINS.get(key, ())
    classes = _SUMMARY_CLASSES.get(key, {})
    matches = _room_climate_sensors(store) if key == "climate" else []
    if not domains and not classes and not matches:
        return []

    for entity_id, state in store.states.items():
        if not store.is_visible(entity_id) and not (
                key == "security" and _is_diagnostic_tamper(store, entity_id, state)):
            continue
        if state.domain in domains:
            matches.append(entity_id)
            continue
        allowed = classes.get(state.domain)
        if allowed and store.device_class_of(entity_id) in allowed:
            matches.append(entity_id)
    return _sorted(store, matches)


def _is_diagnostic_tamper(store, entity_id, state):
    """Home Assistant's security summary takes tamper sensors even where
    they are diagnostic."""
    return (state.domain == "binary_sensor"
            and store.device_class_of(entity_id) == "tamper"
            and store.is_visible(entity_id, include_diagnostic=True))


def _room_climate_sensors(store):
    """The sensors each room is measured by, as named in the area registry.

    Matching on the temperature device class instead would pull in every
    other thermometer in the house, down to the CPUs of the routers.
    """
    sensors = []
    for area in store.areas.values():
        for key in ("temperature_entity_id", "humidity_entity_id"):
            entity_id = area.get(key)
            if entity_id and entity_id in store.states:
                sensors.append(entity_id)
    return sensors


def _maintenance_entities(store):
    matches = []
    for entity_id, state in store.states.items():
        if not store.is_visible(entity_id, any_category=True):
            continue
        device_class = store.device_class_of(entity_id)
        allowed = _MAINTENANCE_CLASSES.get(state.domain)
        if allowed and device_class in allowed:
            matches.append(entity_id)
    return matches


def _energy_entities(store):
    """The statistics configured in the energy dashboard, sources first."""
    entity_ids = []
    for source in store.energy.get("energy_sources") or []:
        for key in ("stat_rate", "stat_energy_from", "stat_energy_to"):
            entity_id = source.get(key)
            if isinstance(entity_id, str) and entity_id in store.states:
                entity_ids.append(entity_id)
        for flow_key in ("flow_from", "flow_to"):
            for flow in source.get(flow_key) or []:
                entity_id = flow.get("stat_energy_from") or flow.get("stat_energy_to")
                if isinstance(entity_id, str) and entity_id in store.states:
                    entity_ids.append(entity_id)
    for device in store.energy.get("device_consumption") or []:
        for key in ("stat_rate", "stat_consumption"):
            entity_id = device.get(key)
            if isinstance(entity_id, str) and entity_id in store.states:
                entity_ids.append(entity_id)

    seen = set()
    return [entity_id for entity_id in entity_ids
            if not (entity_id in seen or seen.add(entity_id))]


def _area_sections(store, options, label):
    sections = []
    by_floor = [(floor, store.areas_on_floor(floor["floor_id"]))
                for floor in store.sorted_floors()]
    by_floor.append(({"floor_id": None, "name": ""}, store.areas_without_floor()))

    for floor, areas in by_floor:
        for area in areas:
            entity_ids = store.entities_in_area(area["area_id"])
            if not entity_ids and options.hide_empty_areas:
                continue
            groups = _device_groups(store, entity_ids, label)
            sections.append(Section(
                "area:%s" % area["area_id"], AREA, area.get("name", ""),
                [entity_id for group in groups for entity_id in group.entity_ids],
                subtitle=floor.get("name", ""), area_id=area["area_id"],
                groups=groups))
    return sections


def _other_devices_section(store, label):
    """The entities of devices that have no room, as Home Assistant's Devices
    entry after the rooms lists them; None where there are none."""
    by_device = {}
    for entity_id in store.states:
        entity = store.entities.get(entity_id)
        if (entity is None or entity.device_id not in store.devices
                or store.area_of(entity_id) or not store.is_visible(entity_id)
                or entity.platform in _OTHER_DEVICES_HIDDEN_PLATFORMS
                or entity.domain in _OTHER_DEVICES_HIDDEN_DOMAINS):
            continue
        by_device.setdefault(entity.device_id, []).append(entity_id)
    if not by_device:
        return None
    groups = [Group(store.device_name(device_id) or label("unnamed_device"),
                    _sorted(store, members))
              for device_id, members in by_device.items()]
    groups.sort(key=lambda group: group.title.lower())
    return Section("devices", AREA, label("devices"),
                   [entity_id for group in groups for entity_id in group.entity_ids],
                   groups=groups)


def _device_groups(store, entity_ids, label):
    """The room's scenes, one group per device, what has none, its automations.

    Scenes and automations are taken out before grouping, as Home Assistant's
    area view does, so one tied to a device still stands with its own kind.
    """
    by_device = {}
    others = []
    scenes, automations = [], []
    for entity_id in entity_ids:
        domain = entity_id.split(".")[0]
        if domain == "scene":
            scenes.append(entity_id)
            continue
        if domain == "automation":
            automations.append(entity_id)
            continue
        entity = store.entities.get(entity_id)
        device_id = entity.device_id if entity is not None else None
        if device_id and store.device_name(device_id):
            by_device.setdefault(device_id, []).append(entity_id)
        else:
            others.append(entity_id)

    groups = [Group(store.device_name(device_id), _sorted(store, members))
              for device_id, members in by_device.items()]
    groups.sort(key=lambda group: group.title.lower())
    if scenes:
        groups.insert(0, Group(label("scenes"), _sorted(store, scenes)))
    if others:
        groups.append(Group(label("others"), _sorted(store, others)))
    if automations:
        groups.append(Group(label("automations"), _sorted(store, automations)))
    return groups


def _sorted(store, entity_ids, name=None):
    """What can be acted on first, then by kind, then by the name the row
    shows.

    A device brings a dozen entities of half a dozen kinds. The ones there is
    something to do with come first - they are drawn as buttons and are what
    anyone came for - and within each half the kinds stand as blocks, so a
    device's switches are together and its sensors are together.
    """
    name = name or store.name_of

    def order(entity_id):
        return (actions.default_action(store, entity_id) is None,
                entity_id.split(".")[0],
                name(entity_id).lower(),
                entity_id)

    return sorted(set(entity_ids), key=order)


