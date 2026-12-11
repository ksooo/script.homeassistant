"""Turns a Home Assistant state into what a Kodi tile shows."""

import colorsys
import datetime
import time

from . import kelvin, strings

# Home Assistant's state colours. It picks these in the frontend, so the
# mapping is mirrored here - the same maintenance caveat as the summaries.
AMBER = "FFFFC107"
GREEN = "FF4CAF50"
RED = "FFF44336"
ORANGE = "FFFF9800"
BLUE = "FF2196F3"
CYAN = "FF00BCD4"
GREY = "FF9CA3AF"
DIM = "FF5A6472"

# Domains whose "on" is simply active.
_ACTIVE_COLOUR = AMBER

# state -> colour, per domain, for the domains Home Assistant colours apart.
_BY_DOMAIN_STATE = {
    "lock": {"locked": GREEN, "unlocked": RED, "open": RED, "jammed": RED,
             "locking": ORANGE, "unlocking": ORANGE, "opening": ORANGE},
    "alarm_control_panel": {
        "disarmed": GREEN, "triggered": RED, "pending": ORANGE, "arming": ORANGE,
        "armed_home": RED, "armed_away": RED, "armed_night": RED,
        "armed_vacation": RED, "armed_custom_bypass": RED},
    "person": {"home": GREEN, "not_home": GREY},
    "device_tracker": {"home": GREEN, "not_home": GREY},
    "climate": {"heat": ORANGE, "cool": BLUE, "heat_cool": AMBER, "auto": GREEN,
                "dry": ORANGE, "fan_only": CYAN},
    "vacuum": {"cleaning": AMBER, "returning": AMBER, "error": RED},
    "water_heater": {"heat_pump": ORANGE, "eco": GREEN, "performance": ORANGE},
}

# Binary sensors whose "on" means trouble rather than activity.
_ALARMING_CLASSES = ("problem", "safety", "smoke", "gas", "moisture", "co",
                     "carbon_monoxide", "tamper", "battery")


_UNAVAILABLE_STATES = ("unavailable", "unknown", "none", "")

_ACTIVE_STATES = ("on", "open", "opening", "closing", "unlocked", "home",
                  "playing", "cleaning", "returning", "heat", "cool", "auto",
                  "heat_cool", "dry", "fan_only", "active")

_RUNNABLE_DOMAINS = ("scene", "script", "button", "input_button")

# Domains whose state is a time - when the entity last did its thing - and
# sensors that hold one (TIMESTAMP_STATE_DOMAINS, SENSOR_TIMESTAMP_DEVICE_CLASSES).
_TIMESTAMP_DOMAINS = ("ai_task", "button", "conversation", "event", "image",
                      "infrared", "input_button", "notify", "radio_frequency",
                      "scene", "stt", "tag", "tts", "wake_word", "datetime")
_TIMESTAMP_CLASSES = ("timestamp", "uptime")

# selectUnit's thresholds: a unit holds until the count reaches the limit,
# then the next takes over - 44 seconds, but 1 minute rather than 45 seconds.
_RELATIVE = ((45, 1, "ago_second", "ago_seconds"),
             (45, 60, "ago_minute", "ago_minutes"),
             (22, 3600, "ago_hour", "ago_hours"),
             (5, 86400, "ago_day", "ago_days"),
             (4, 7 * 86400, "ago_week", "ago_weeks"),
             (11, 30.44 * 86400, "ago_month", "ago_months"),
             (None, 365.25 * 86400, "ago_year", "ago_years"))

# Counts that Intl.RelativeTimeFormat says in words, as Home Assistant's
# numeric "auto" has it; a count of one does so through each unit's own
# string ("yesterday", "last week").
_RELATIVE_WORDS = {(1, 0): "ago_now", (86400, 2): "ago_two_days"}


def state_text(store, entity_id, translate=None):
    """The value line of a tile.

    The wording is Home Assistant's own, down to the device class of a binary
    sensor, so that a row reads here as it reads there. Two things this addon
    words itself, because Home Assistant has no state for them: a row that
    cannot be reached, and one that is there to be run.
    """
    tr = translate or strings.fallback
    state = store.states.get(entity_id)
    if state is None or state.state in _UNAVAILABLE_STATES:
        return tr("unavailable")

    domain = state.domain
    attributes = state.attributes

    if domain in _RUNNABLE_DOMAINS:
        return tr("run")

    if is_timestamp(store, entity_id):
        # Home Assistant's tiles say how long ago, not when.
        return relative_time(state.state, time.time(), tr) or state.state

    word = _word(store, entity_id, state.state)

    if domain == "light":
        brightness = attributes.get("brightness")
        if state.state != "on" or brightness is None:
            return word
        return "%s  %d %%" % (word, round(float(brightness) / 255.0 * 100))

    if domain == "cover":
        position = attributes.get("current_position")
        if position is not None and state.state in ("open", "opening", "closing"):
            return "%s  %d %%" % (word, int(position))
        return word

    if domain == "climate":
        text = _hvac_text(store, entity_id, state, word)
        current = attributes.get("current_temperature")
        target = attributes.get("temperature")
        unit = store.unit_of_temperature
        if current is not None and target is not None:
            return "%s  %s -> %s %s" % (text, localised(store, _number(current)),
                                        localised(store, _number(target)), unit)
        if current is not None:
            return "%s  %s %s" % (text, localised(store, _number(current)), unit)
        return text

    if domain == "media_player":
        title = attributes.get("media_title")
        if title and state.state in ("playing", "paused"):
            return "%s: %s" % (word, title)
        return word

    if domain == "weather":
        temperature = attributes.get("temperature")
        if temperature is None:
            return word
        return "%s  %s %s" % (word, localised(store, _number(temperature)),
                              attributes.get("temperature_unit", ""))

    if domain in ("sensor", "number", "input_number", "counter"):
        unit = attributes.get("unit_of_measurement")
        if _is_number(state.state):
            value = _state_number(store, entity_id, state)
            return "%s %s" % (value, unit) if unit else value
        return word

    return word


# The separators Home Assistant's number formats put between thousands and
# before the decimals.
_NUMBER_FORMATS = {
    "comma_decimal": (",", "."),
    "decimal_comma": (".", ","),
    "space_comma": ("\u202f", ","),
    "none": ("", "."),
}


def localised(store, text):
    """A number written as plain digits, "1234.5", as the user has Home
    Assistant write numbers: "1.234,5" with a decimal comma.

    Where the profile leaves it to the language, German takes the comma and
    everything else the point; the add-on speaks no other languages.
    """
    style = store.number_format
    if style not in _NUMBER_FORMATS:
        style = "decimal_comma" if store.language == "de" else "comma_decimal"
    group, decimal = _NUMBER_FORMATS[style]
    sign = "-" if text.startswith("-") else ""
    whole, _, fraction = text[len(sign):].partition(".")
    if not whole.isdigit():
        return text
    if group and len(whole) > 3:
        whole = "{:,}".format(int(whole)).replace(",", group)
    return sign + whole + (decimal + fraction if fraction else "")


def _state_number(store, entity_id, state):
    """A numeric state with the decimals Home Assistant shows it with, as
    getNumberFormatOptions and getDefaultFormatOptions decide: the entity's
    display precision, two for an amount of money, none for a whole number
    that moves in whole steps, else as many as the state itself carries."""
    text = state.state.strip()
    number = float(text)
    places = store.display_precision(entity_id)
    if places is None and _is_currency(store, entity_id, state):
        places = 2
    if places is None and _is_whole(state.attributes.get("step")) and _is_whole(text):
        places = 0
    if places is None:
        if "e" in text.lower():
            return localised(store, _number(text))
        places = len(text.split(".", 1)[1]) if "." in text else 0
    return localised(store, "%.*f" % (places, number))


def _is_currency(store, entity_id, state):
    """Money in a currency of its own: Home Assistant writes it with two
    places. A unit that is no currency code, such as €/L, is formatted as
    any number."""
    unit = state.attributes.get("unit_of_measurement") or ""
    return (store.device_class_of(entity_id) == "monetary"
            and len(unit) == 3 and unit.isalpha() and unit.isupper())


def _is_whole(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return False
    return number == int(number)


def _word(store, entity_id, state):
    """Home Assistant's word for a state, or the state itself."""
    return state_word(store, entity_id, state) or _readable(state)


def _readable(value):
    """A state Home Assistant has no word for, made presentable.

    Only a slug is tidied. A sensor whose value is a sentence, a name or an
    address is not a state to be capitalised, and rubbing out its underscores
    would ruin it - "Built-in Speaker" is not "Built-in speaker".
    """
    text = str(value)
    if text.islower() and text.replace("_", "").isalnum():
        return text.replace("_", " ").capitalize()
    return text


def colour(store, entity_id):
    """The tint for an entity's icon, as an ARGB string for the skin."""
    state = store.states.get(entity_id)
    if state is None or state.state in _UNAVAILABLE_STATES:
        return DIM
    if state.domain == "light" and state.attributes.get("rgb_color"):
        tint = _lamp_colour(state.attributes["rgb_color"])
        if tint:
            return tint

    by_state = _BY_DOMAIN_STATE.get(state.domain)
    if by_state and state.state in by_state:
        return by_state[state.state]

    device_class = store.device_class_of(entity_id)
    if state.state == "on" and device_class in _ALARMING_CLASSES:
        return RED
    if state.domain == "sensor" and device_class == "battery":
        value = _as_number(state.state)
        if value is not None:
            # The three bands Home Assistant paints a battery in.
            return GREEN if value >= 70 else ORANGE if value >= 30 else RED
    if state.state in ("jammed", "error"):
        return RED
    if state.domain in _RUNNABLE_DOMAINS:
        return GREY
    if state.state in _ACTIVE_STATES:
        return _ACTIVE_COLOUR
    return GREY


def _lamp_colour(rgb):
    """A lit lamp's own colour, as the tile card draws it: a pale colour
    strengthened and white turned light grey, so that either stands out."""
    try:
        red, green, blue = (float(channel) for channel in rgb)
    except (TypeError, ValueError):
        return None
    hue, saturation, value = colorsys.rgb_to_hsv(red, green, blue)
    if saturation < 0.1:
        value = 225
    elif saturation < 0.4:
        saturation = 0.4
    return _argb(colorsys.hsv_to_rgb(hue, saturation, value))


def _as_number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def room_text(store, entity_id):
    """The room a row belongs to."""
    area_id = store.area_of(entity_id)
    area = store.areas.get(area_id) if area_id else None
    return area.get("name", "") if area else ""


def option_text(store, entity_id, attribute, value):
    """Home Assistant's own wording for one value out of an option list.

    Four keys, most specific first: what the integration calls that
    attribute's values, what the domain calls them, and the same two again for
    values that are really states - a select's options, a thermostat's modes.
    An untranslated value reads as it arrived, which is what every list showed
    before: "cellar_club" rather than the sound field's name.
    """
    keys = (_attribute_keys(store, entity_id, attribute, value)
            + _state_keys(store, entity_id, value))
    return _translated(store, keys) or str(value)


def option_texts(store, entity_id, attribute, values):
    """The same for a whole list, in the order Home Assistant gave it."""
    return [option_text(store, entity_id, attribute, value) for value in values]


def state_word(store, entity_id, state):
    """Home Assistant's own word for a state, or "" where it has none."""
    return _translated(store, _state_keys(store, entity_id, state))


def attribute_word(store, entity_id, attribute, value):
    """Home Assistant's own word for an attribute's value, or "" where it has none."""
    return _translated(store, _attribute_keys(store, entity_id, attribute, value))


def _attribute_keys(store, entity_id, attribute, value):
    if not attribute:
        return []
    domain = entity_id.split(".", 1)[0]
    entity = store.entities.get(entity_id)
    keys = []
    if entity is not None and entity.translation_key:
        keys.append("component.%s.entity.%s.%s.state_attributes.%s.state.%s"
                    % (entity.platform, domain, entity.translation_key,
                       attribute, value))
    device_class = store.device_class_of(entity_id)
    if device_class:
        keys.append("component.%s.entity_component.%s.state_attributes.%s.state.%s"
                    % (domain, device_class, attribute, value))
    keys.append("component.%s.entity_component._.state_attributes.%s.state.%s"
                % (domain, attribute, value))
    return keys


def _state_keys(store, entity_id, value):
    """Where Home Assistant keeps the word for a state.

    Its own order: what the integration calls it, then what the domain calls it
    for this device class - a window sensor is open, not on - then the domain's
    plain wording. The domain comes from the entity id rather than the
    registry, because an entity without a registry entry, and sun.sun is one,
    still has a domain.
    """
    domain = entity_id.split(".", 1)[0]
    entity = store.entities.get(entity_id)
    keys = []
    if entity is not None and entity.translation_key:
        keys.append("component.%s.entity.%s.%s.state.%s"
                    % (entity.platform, domain, entity.translation_key, value))
    device_class = store.device_class_of(entity_id)
    if device_class:
        keys.append("component.%s.entity_component.%s.state.%s"
                    % (domain, device_class, value))
    keys.append("component.%s.entity_component._.state.%s" % (domain, value))
    return keys


def _translated(store, keys):
    for key in keys:
        text = store.translations.get(key)
        if text:
            return str(text)
    return ""


def _hvac_text(store, entity_id, state, word):
    """What a thermostat is doing, which is not the same as its mode.

    Home Assistant words hvac_action as the value of an attribute and the mode
    as a state, so the two come from different keys.
    """
    action = state.attributes.get("hvac_action")
    if not action:
        return word
    return option_text(store, entity_id, "hvac_action", action)


def _is_number(value):
    try:
        float(value)
        return True
    except (TypeError, ValueError):
        return False


def number_text(value):
    """A number as the tiles show it: whole where it is whole, else at most
    two places."""
    return _number(value)


def _number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if number == int(number):
        return str(int(number))
    return ("%.2f" % number).rstrip("0").rstrip(".")


def is_timestamp(store, entity_id):
    """Whether the entity's state is a point in time."""
    state = store.states.get(entity_id)
    if state is None:
        return False
    return (state.domain in _TIMESTAMP_DOMAINS
            or (state.domain == "sensor"
                and store.device_class_of(entity_id) in _TIMESTAMP_CLASSES))


def relative_time(iso, now, tr):
    """How long ago, as Home Assistant puts it: "5 minutes ago"."""
    moment = parse_time(iso)
    if moment is None:
        return ""
    return ago(moment.timestamp(), now, tr)


def ago(timestamp, now, tr):
    """How long ago a moment in seconds since the epoch was."""
    seconds = max(0.0, now - timestamp)
    for limit, size, one, many in _RELATIVE:
        count = int(round(seconds / size))
        if limit is None or count < limit:
            word = _RELATIVE_WORDS.get((size, count))
            if word:
                return tr(word)
            return tr(one) if count == 1 else tr(many) % count
    return ""


def parse_time(iso):
    try:
        moment = datetime.datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None
    if moment.tzinfo is None:
        return None
    return moment


def hs_colour(hue, saturation):
    """A hue and saturation at full brightness, as an ARGB string for the
    skin - hsv2rgb with the value at its top, as Home Assistant draws it."""
    return _argb(_hs_rgb(hue, saturation))


def favourite_swatch(favourite, attributes):
    """The ARGB colour a favourite is drawn in, converted as Home
    Assistant's ha-favorite-color-button does; white for what it cannot
    read."""
    try:
        if "hs_color" in favourite:
            hue, saturation = favourite["hs_color"]
            return _argb(_hs_rgb(float(hue), float(saturation)))
        if "color_temp_kelvin" in favourite:
            return _argb(kelvin.rgb(float(favourite["color_temp_kelvin"])))
        if "rgb_color" in favourite:
            red, green, blue = favourite["rgb_color"]
            return _argb((float(red), float(green), float(blue)))
        if "rgbw_color" in favourite:
            return _argb(_rgbw_rgb(*(float(c) for c in favourite["rgbw_color"])))
        if "rgbww_color" in favourite:
            return _argb(_rgbww_rgb(
                [float(c) for c in favourite["rgbww_color"]],
                attributes.get("min_color_temp_kelvin") or 2700,
                attributes.get("max_color_temp_kelvin") or 6500))
    except (TypeError, ValueError, ZeroDivisionError):
        pass
    return "FFFFFFFF"


def favourite_note(favourite):
    """The words under a favourite in focus: its colour temperature, if it
    is one."""
    try:
        return "%d K" % int(favourite["color_temp_kelvin"])
    except (KeyError, TypeError, ValueError):
        return ""


def _hs_rgb(hue, saturation):
    red, green, blue = colorsys.hsv_to_rgb(hue / 360.0, saturation / 100.0, 1.0)
    return red * 255, green * 255, blue * 255


def _rgbw_rgb(red, green, blue, white):
    return _match_max_scale((red, green, blue, white),
                            (red + white, green + white, blue + white))


def _rgbww_rgb(rgbww, low_kelvin, high_kelvin):
    red, green, blue, cold, warm = rgbww
    white = (0, 0, 0)
    if cold + warm:
        high_mireds = 1000000 // low_kelvin
        low_mireds = 1000000 // high_kelvin
        mireds = low_mireds + warm / (cold + warm) * (high_mireds - low_mireds)
        if mireds:
            white = kelvin.rgb(1000000 // mireds)
    level = max(cold, warm) / 255.0
    return _match_max_scale(rgbww, [channel + tint * level for channel, tint
                                    in zip((red, green, blue), white)])


def _match_max_scale(given, made):
    """made, scaled so that its brightest channel is given's brightest."""
    factor = max(given) / max(made) if max(made) else 0.0
    return [int(channel * factor + 0.5) for channel in made]


def _argb(rgb):
    return "FF%02X%02X%02X" % tuple(max(0, min(255, int(channel + 0.5)))
                                    for channel in rgb)
