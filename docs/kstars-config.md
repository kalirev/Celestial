# KStars / Ekos setup

KStars 3.8.4 on Fedora 45. If dialogs freeze under Wayland, launch with:

```sh
QT_QPA_PLATFORM=xcb kstars &> ~/kstars.log &
```

## Project folder

```
~/Celestial/
├── config/     edited KStars / Stellarium files
├── FITS/       captures (KStars default FITS directory)
├── logs/       session logs
├── plans/      observing lists, session plans
└── tools/      skyctl, preflight, launchers
```

Files KStars must read stay in `~/.local/share/kstars/` as **symlinks to the real copies in `config/`**, so backing up the project folder backs up everything.

| Real file | Linked from | Why |
|---|---|---|
| `config/satellites.dat` | `~/.local/share/kstars/satellites.dat` | Stock file points at a dead CelesTrak group (`last-30-days`, 404); line removed, http → https |

## Locations (Settings → Geographic)

| Name | Use | Coordinates |
|---|---|---|
| Home city (built-in) | Default: testing, Moon, planets | city entry |
| JT – Jumbo Rocks (custom) | Deep sky, new moon | ~33.99°N, 116.06°W, ~4,400 ft |
| JT – Cottonwood (custom) | Darker southern sky | ~33.75°N, 115.82°W, ~3,000 ft |

Custom entries are stored locally and work offline. Phone GPS works without cell coverage for exact coordinates on site.

## Time

- Before leaving: `timedatectl` must show `System clock synchronized: yes`.
- In the field: **Time → Set Time to Now**. Ekos syncs mount time on startup.

## Configure KStars

| Page | Settings |
|---|---|
| Catalogs | Star density max; star names on; all DSO catalogs; DSO names on; faint limit zoomed in 36, zoomed out 10 |
| Solar System | All bodies, names, images; asteroids show/download to mag 15; comet names within 5 AU |
| Satellites | Show, labels, only visible, all categories; Last Launches unticked; Update TLEs |
| Supernovae | Show limit 19, alert limit 13 |
| Guides | Western sky culture, Latin names; constellation lines, boundaries, highlight; Milky Way filled; ecliptic, equator, local meridian; opaque ground; auto grid |
| Colors | Night Vision |
| INDI | FITS dir `~/Celestial/FITS`; telescope crosshair, status messages; External Sky Map off |
| Ekos → MCP | Enabled, port 8765; Read-only mode off (least privilege comes from the read-only token) |
| Advanced | Refraction correction on; hide objects while moving |

![Catalog downloader](images/26-catalog-downloader.png)

## Eyepiece FOV circles (Settings → FOV Symbols)

Telescope FL 500, then Compute FOV:

| Name | Eyepiece FL | AFOV | Field |
|---|---|---|---|
| 40mm | 40 | 43° | ~206′ |
| 40mm + 3x | 13.33 | 43° | ~69′ |
| 9mm | 9 | 52° | ~56′ |
| 9mm + 3x | 3 | 52° | ~19′ |

## Equipment

Telescope: Orion StarBlast, Newtonian, 114mm aperture, 500mm FL. Ekos optical train scope → Orion StarBlast.

## Ekos profiles

| Profile | Devices | Notes |
|---|---|---|
| Simulators | Telescope, CCD, Focuser Simulator | For testing and AI demos |
| AutoTracker | Skywatcher Alt-Az, Joystick, CCD Simulator (placeholder; Ekos requires a camera) | Serial 9600 on the FTDI by-id port; park = level, true north |

![Profile editor](images/21-ekos-profile-editor.png)

## AI (MCP)

```sh
claude mcp add --scope user --transport http ekos http://127.0.0.1:8765/mcp \
  --header "Authorization: Bearer <TOKEN>"
```

Register with **user** scope so it works from any folder. Keep tokens out of chats, screenshots and git; regenerate if exposed. Plan: a second `ekos-ro` entry with the read-only token for everyday use.

![AI reading Ekos status](images/11-claude-ekos-status.png)

## Pre-trip checklist (needs internet, ≤ 2 days before)

- [ ] Update TLEs; comets and asteroids (Data → Updates)
- [ ] Observing list saved to `plans/`
- [ ] AI session plan made at home
- [ ] Backup: `tar czf ~/Celestial/config/kstars-backup-$(date +%F).tgz ~/.config/kstarsrc ~/.local/share/kstars` (kept out of git)

## Offline vs online

| Works offline | Needs internet |
|---|---|
| Sky map, catalogs, planner, saved lists | Cloud AI |
| Ekos + INDI + mount + gamepad | TLE / comet updates |
| Plate solving (index files pre-downloaded) | Catalog downloads |
| Phone GPS | Weather |
| Local LLM fallback (planned) | — |
