"""Accessible IANA time-zone filtering for wx.ComboBox controls."""

import wx

US_TIMEZONES = (
    "America/New_York",
    "America/Chicago",
    "America/Denver",
    "America/Los_Angeles",
    "America/Phoenix",
    "America/Anchorage",
    "Pacific/Honolulu",
)


def _normalized(value):
    return " ".join(str(value).strip().casefold().replace("_", " ").split())


def filter_timezones(query, zones):
    """Return matching IANA zones, with exact and prefix matches first."""
    all_zones = tuple(dict.fromkeys(str(zone) for zone in zones))
    query_text = _normalized(query)
    if not query_text:
        available = set(all_zones)
        priority = tuple(zone for zone in US_TIMEZONES if zone in available)
        priority_set = set(priority)
        return priority + tuple(sorted(zone for zone in all_zones if zone not in priority_set))
    terms = tuple(query_text.split())
    exact = []
    prefix = []
    contains = []
    for zone in all_zones:
        normalized = _normalized(zone)
        if not all(term in normalized for term in terms):
            continue
        if normalized == query_text:
            exact.append(zone)
        elif normalized.startswith(query_text):
            prefix.append(zone)
        else:
            contains.append(zone)
    matches = exact + prefix + contains
    priority_set = set(zone for zone in US_TIMEZONES if zone in set(matches))
    priority = tuple(zone for zone in US_TIMEZONES if zone in priority_set)
    remainder = tuple(zone for zone in matches if zone not in priority_set)
    return tuple(priority + remainder)


def bind_timezone_filter(combo, zones):
    """Filter a combo's choices while preserving the user's typed text."""
    all_zones = tuple(dict.fromkeys(str(zone) for zone in zones))
    updating = [False]
    initial_value = combo.GetValue()

    def update(_event=None):
        if updating[0]:
            return
        query = combo.GetValue()
        matches = filter_timezones(query, all_zones)
        current = tuple(combo.GetItems())
        if current == matches:
            return
        updating[0] = True
        try:
            combo.Set(list(matches))
            combo.SetValue(query)
        finally:
            updating[0] = False

    combo.Bind(wx.EVT_TEXT, update)
    updating[0] = True
    try:
        combo.Set(list(filter_timezones("", all_zones)))
        combo.SetValue(initial_value)
    finally:
        updating[0] = False
    return update


def filter_choices(query, choices):
    """Filter a short choice list and keep exact/prefix matches first."""
    all_choices = tuple(dict.fromkeys(str(choice) for choice in choices))
    query_text = _normalized(query)
    if not query_text:
        return all_choices
    exact = []
    prefix = []
    contains = []
    for choice in all_choices:
        normalized = _normalized(choice)
        if query_text not in normalized:
            continue
        if normalized == query_text:
            exact.append(choice)
        elif normalized.startswith(query_text):
            prefix.append(choice)
        else:
            contains.append(choice)
    return tuple(exact + prefix + contains)


def bind_choice_filter(combo, choices):
    """Filter a ComboBox without discarding typed custom values."""
    all_choices = tuple(dict.fromkeys(str(choice) for choice in choices))
    updating = [False]

    def update(_event=None):
        if updating[0]:
            return
        query = combo.GetValue()
        matches = filter_choices(query, all_choices)
        if tuple(combo.GetItems()) == matches:
            return
        updating[0] = True
        try:
            combo.Set(list(matches))
            combo.SetValue(query)
        finally:
            updating[0] = False

    combo.Bind(wx.EVT_TEXT, update)
    update()
    return update
