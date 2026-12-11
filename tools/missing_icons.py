#!/usr/bin/env python3
"""Names the icons Home Assistant gives entities that the addon does not ship.

An entity whose icon is not in tools/icons.txt shows the plain circle. Most
such icons arrive with a newly installed integration, which declares icons
of its own. Every icon an entity can show is checked: the one it shows now,
and those its integration declares for its other states. Run this against a
real installation, add what it names to tools/icons.txt and render the icons
with tools/make_icons.py.

    python3 tools/missing_icons.py https://homeassistant.example.com <token>

The address and token may also come from HA_URL and HA_TOKEN.
"""

import os
import sys

ADDON = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ADDON)

from resources.lib import icons, model  # noqa: E402  (path set up above)
from resources.lib.ha import auth as ha_auth  # noqa: E402
from resources.lib.ha import client as ha_client  # noqa: E402

LIST = os.path.join(ADDON, "tools", "icons.txt")


def shipped():
    with open(LIST, encoding="utf-8") as handle:
        return {line.strip() for line in handle
                if line.strip() and not line.startswith("#")}


def store_of(url, token):
    client = ha_client.HomeAssistant(url, ha_auth.Authenticator(url, token=token))
    client.connect()
    try:
        store = model.Store()
        store.load(client)
        return store
    finally:
        client.close()


def possible_icons(store, entity_id):
    """The icon shown now, and every one the integration declares for it."""
    names = {icons.icon_for(store, entity_id)}
    entity = store.entities.get(entity_id)
    if entity is not None and entity.translation_key:
        declared = (store.icon_translations.get(entity.platform, {})
                    .get(entity.domain, {}).get(entity.translation_key)) or {}
        names.add(declared.get("default", ""))
        names.update((declared.get("state") or {}).values())
    return {name.split(":", 1)[-1] for name in names if name}


def main(argv):
    url = (argv[1] if len(argv) > 1 else os.environ.get("HA_URL", "")).rstrip("/")
    token = argv[2] if len(argv) > 2 else os.environ.get("HA_TOKEN", "")
    if not url or not token:
        sys.stderr.write(__doc__)
        return 2

    store = store_of(url, token)
    have = shipped()
    missing = {}
    for entity_id in store.states:
        # Config entities are shown only under maintenance, as batteries and
        # problem sensors, whose icons come from the add-on's own rules.
        if not store.is_visible(entity_id, include_diagnostic=True):
            continue
        entity = store.entities.get(entity_id)
        platform = entity.platform if entity is not None else "-"
        for name in possible_icons(store, entity_id) - have:
            missing.setdefault(name, []).append("%s (%s)" % (entity_id, platform))

    for name in sorted(missing):
        print(name)
        for entity in sorted(missing[name]):
            print("  " + entity)
    if not missing:
        print("%d entities, every icon shipped" % len(store.states))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
