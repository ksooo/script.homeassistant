# Home Assistant Dashboard for Kodi

Shows the contents of the Home Assistant **Home** dashboard inside Kodi: your
favourites, the light, climate, security, maintenance, weather and energy
summaries, every area grouped by floor, floors in the order Home Assistant
lists them, and after them the devices that have no room. Under the light,
climate, security, media and maintenance summaries a line says how things
stand, as on Home Assistant's summary cards: "2 on", "All secure", "1 low
battery". Inside an area the entities sit under their device. Every entity
carries its Material Design icon in a tinted circle, coloured by state the way
Home Assistant colours it - a locked lock green, an unlocked one red, a lit
lamp in its own colour. States update live, and devices can be switched with
the remote.

![icon](resources/icon.png)

## Requirements

* Kodi 19 (Matrix) or newer
* Home Assistant 2026.4 or newer, reachable from the Kodi machine

No Python modules besides Kodi's own are needed. The add-on speaks the Home
Assistant WebSocket API through a small RFC 6455 client of its own, because
Kodi ships none and the registries are not available over REST.

## Setup

1. Install the add-on and enable it.
2. Open its settings.
3. Enter the URL of your Home Assistant instance, for example
   `http://homeassistant.local:8123` or your Nabu Casa URL.
4. Enter user name and password, or paste a long-lived access token under
   *Advanced*. A token takes precedence when both are set.
5. Press **Test connection**.

The password is stored unencrypted in `userdata/addon_data/script.homeassistant/settings.xml`,
as Kodi stores all settings. A long-lived token is the safer choice where the
Kodi machine is not fully under your control: it can be revoked on its own in
Home Assistant under *Profile -> Security*.

If two-factor authentication is enabled, the add-on asks for the code during
login; it walks whatever steps Home Assistant declares.

## Usage

| Action | What it does |
|---|---|
| Up / down in the section list | Pick a section - the rows follow at once, nothing to confirm |
| Up / down in the rows | Device headings are stepped over, they hold no selection |
| Left / right | Walk between the two lists and the scrollbar each of them has |
| Select on a section | Move on to the rows |
| Select on a row | Act on the entity, offer the commands it understands, or open its window |
| Info on a row | The entity's details: its state, its times and every attribute it reports |
| Context menu | All other actions, the entity's details, and adding it to Kodi's favourites or removing it there |
| Back | Close |

Select does what the entity's domain suggests - toggling a light, opening a
cover, running a scene. Where the state does not say what is wanted it asks
instead, offering the commands the entity reports: a vacuum, a lock, a
thermostat, an alarm panel and a water heater all do that. A media player gets
a window of its own instead, see below. Anything that could surprise is in the
context menu only: installing an update, triggering an automation.

Lists to choose from, the context menu, questions and numbers come up in
dialogs of the add-on's own look rather than Kodi's, each naming the entity
it is about and ticking the current choice where there is one. A number is
typed or stepped in on a pad that shows the entity's bounds and takes
fractions; a numeric alarm code is typed there too, hidden. Only the
keyboard and the settings stay Kodi's.

A lamp's menu sets its brightness and colour temperature on a slider, and
its colour on two: hue and saturation, the two values Home Assistant's
colour wheel picks, which a remote steers more easily than a wheel. Its
favourite colours, the ones Home Assistant offers under the lamp, open as
swatches in rows: Select sets the one in focus, and they stay open for the
next. They are edited in Home Assistant.

## The media window

Select on a media player opens a window rather than a list of commands. It is
Home Assistant's own dialog for a player, built from the same rules: what is
on screen follows the player's state and its `supported_features`, so a player
that is off offers nothing but its power button, and one that is playing
offers everything it reports.

| Part | Shows |
|---|---|
| Cover | the artwork, or a music note where there is none |
| Title and description | the title tidied the way Home Assistant tidies it, with artist, album, show or channel below it, chosen by media type |
| Progress | elapsed and total time, and a slider to seek with where the player can seek |
| Transport | previous, play, pause, stop, next, and shuffle and repeat - the transport icons name the press, shuffle and repeat show the setting they are in, as Home Assistant draws them |
| Volume | mute, a slider and two step buttons, whichever of them the player reports |
| Bottom row | browse media, connect, input, sound mode, on and off |
| Foot | what the control in focus does |

A player that cannot be reached says so and offers nothing else. One joined to
others carries their number on the connect button, and the connect dialog
lists the players Home Assistant lists for it, the player itself at the head.

Browsing walks one level per dialog, a list rather than Home Assistant's grid
of tiles. Picking something playable plays it.

The transport actions work in the window as well - play/pause, stop, next and
previous - wherever the focus happens to be.

## How the dashboard is reconstructed

Home is not a Lovelace dashboard. `get_panels` reports it as a panel of its
own - `component_name: "home"`, with a panel each for its summaries - so there
are no views, no cards and no configuration to fetch. Nor is it a Lovelace
strategy, which would at least leave a declaration behind to read. What is
stored is the input the panel works from, and that is what this add-on reads:

| Section | Source |
|---|---|
| Favourites | `frontend/get_system_data` key `home` |
| Summaries | the `shortcuts` in the same data, hidden ones skipped, and those Home Assistant leaves out for having nothing to show |
| Areas | floor, area, device and entity registries; entities grouped under their device |
| Devices | devices without a room, with what Home Assistant's other devices view leaves out (automations, scripts, phones' trackers and the like) left out here too |
| Grouping | a room's section groups by device, a summary groups by floor and room; favourites keep the order Home Assistant holds them in |
| Values | `get_states` plus a `state_changed` subscription |
| Energy | `energy/get_prefs` |

Everything is read at runtime and kept current by subscriptions. Adding a
favourite in Home Assistant, renaming an entity, moving it to another room or
hiding it shows up in Kodi without a restart.

## Cameras

A camera row carries a still from `/api/camera_proxy`, refreshed on the
interval set in the add-on settings and only for the section on screen, and
asked for at preview size, as Home Assistant's frontend does. The
still is written to a file under `special://temp` rather than handed to Kodi
as a URL: Kodi caches images by URL, and a picture that changes every ten
seconds would fill its texture database; only what lies under
`special://temp` it reads afresh each time. Two file names per camera
alternate, because Kodi holds on to a file it has already read under the
same path. The files stay, so a row shows the camera's last still at once -
after a restart too - until the fresh one arrives; those of a camera Home
Assistant no longer has are deleted when the add-on starts.

OK on a camera plays its live picture in Kodi's own player, by the first of
three ways that is there:

1. The camera's own stream URL - RTSP, RTSPS, HTTP or HTTPS - entered per
   camera on the settings page "Cameras", where the camera answers on it.
2. Home Assistant's WebRTC, through the
   [WebRTC inputstream](https://github.com/ksooo/inputstream.webrtc), 22.1.0
   or later, where Home Assistant offers it for the camera. Without the
   inputstream add-on installed and enabled, such a camera plays nothing and
   a notice says what is missing.
3. Home Assistant's HLS stream.

A way that is found but will not play gives way to the next.

A Reolink camera that pans and tilts can be steered with the arrow keys while
it plays, and OK sends it to its home position. Where it zooms, page up and
down - channel up and down on most remotes - or Kodi's zoom actions zoom it,
shown as two lenses beside the steering cross; on a camera with two lenses,
such as a TrackMix, only on the lens that zooms. On a remote without page
keys, holding OK switches the arrows between steering and zooming.

## Kodi favourites

An entity that OK acts on can be added to Kodi's favourites from its context
menu, and removed there again. Choosing the favourite does what OK does on
the dashboard, without the dashboard coming into view: a dialog with nothing
in it lies over the window the favourite was chosen in, Kodi's busy spinner
shows while Home Assistant is reached, and Kodi comes back to that window
afterwards. The favourite is named with the entity's device in front and
carries the entity's icon, from a second set of the icons at 256 pixels, with
Home Assistant's logo in its top left corner. That icon is drawn when the
favourite is added and kept in the add-on's profile folder, under
`favourites`, named after the icon and the logo: Kodi keeps an image in its
texture cache by path, so a logo changed by an update gets a file of its
own. The icons of favourites removed since are deleted when the dashboard
opens. A favourite added before the logo came keeps its plain icon until it
is added again.

A favourite points at `plugin://script.homeassistant/?entity_id=...`, which
is why the add-on has a plugin entry point beside its script: Kodi keeps only
the script's id of a `RunScript` favourite, so every entity would count as
the same one. Kodi therefore labels the favourite "Play media", whatever the
entity is.

## Limits

* **The summary rules live in the add-on.** Which device class counts as
  "security" and what belongs under "maintenance" is decided in Home
  Assistant's frontend code, and no API exposes it. `resources/lib/sections.py`
  reimplements those rules; if Home Assistant changes them, this add-on needs
  an update to follow.
* **Icons are shipped, not fetched.** Kodi renders no SVG, so the icons are
  rasterised to PNG at build time: every Material Design icon tagged Home
  Automation, Weather, Battery or Lock, plus everything the add-on's rules and
  the integrations name - 1303 in all and 862 KB together. An entity whose
  icon is outside that set shows the plain circle; `tools/missing_icons.py`
  names such icons, and running `tools/make_icons.py` after adding them to
  `tools/icons.txt` fixes that.
* **Only the last icon rule lives in the add-on.** An explicit `icon`
  attribute and the icons an integration declares both come from Home
  Assistant, over `frontend/get_icons`. Just the fallback by domain and device
  class is decided in the frontend with no API to ask, so
  `resources/lib/icons.py` mirrors that step - the same maintenance caveat as
  the summaries above.
* **Only the Home dashboard.** A storage dashboard with custom cards is not
  rendered; its card types would each need an equivalent here.

## Development

Everything these scripts produce is checked in, so nothing here needs running
to use the add-on. Each has one occasion to be run:

| Run | After changing |
|---|---|
| `python3 tools/missing_icons.py <url> <token>` | Home Assistant, when an integration is added: it names the icons entities can show that the add-on does not ship yet |
| `python3 tools/make_icons.py` and `python3 tools/make_icons.py --large` | `tools/icons.txt`, when an entity icon joins the shipped set; the second renders the 256 pixel icons for Kodi favourites |
| `python3 tools/make_textures.py` | the colours or geometry in that script, when a skin texture should look different; it also cuts the logo for a favourite's icon out of `resources/icon.png` |

Both are deterministic, so a rerun without changes produces no diff - except
that QuickLook rounds a few edge pixels of the odd icon differently from run
to run; such changes are noise and are best reverted.
`make_icons.py` fetches the Material Design path data once and rasterises with
`rsvg-convert`, falling back to macOS QuickLook.

The add-on icon is the Home Assistant logo from
https://thesvg.org/icon/home-assistant, kept as `tools/icon.svg` with a margin
so Kodi cannot clip it. No script turns it into `resources/icon.png` - that was
done once by hand.

The fanart is a photograph by Jarosław Ceborski, taken from Wikimedia Commons
under CC0, cropped to sixteen to nine and dimmed so that it sits behind a dark
skin: https://commons.wikimedia.org/wiki/File:Living_room_(Unsplash).jpg. CC0
asks for nothing, but the add-on should be able to say where its pictures came
from.

The modules under `resources/lib` that build the dashboard - `model`, `sections`,
`formatting`, `actions` and everything under `ha` - do not import Kodi and can
be exercised outside it.

## Licence

GPL-2.0-or-later, see [LICENSE.txt](LICENSE.txt).
