# Madad MCP

Madad answers family questions using the calendar, local venues, school exports, household wiki, and viewing history. One stdio server supplies structured results to local clients. The kitchen publisher and a private browser preview use those results.

| Family question | MCP tool | What it checks |
| --- | --- | --- |
| When are we free together? | `find_free_windows` | Gaps in the exported calendar, its date range, and its last check time. |
| What’s happening nearby? | `find_outings` | The Long Island Children’s Museum schedule, Great Neck and Sea Cliff library listings discovered via Treg, and saved walks. Search leads carry their own status. |
| Where could we eat? | `find_zabiha_food` | HMS certification for the named branch, covered products, and expiry. Drive time is optional. Future hours need checking. |
| Can we do both and get back in time? | `compare_outing_plans` | Calendar gaps, fixed sessions or drop-ins, driving legs, meal duration, and remaining time. |
| How do this quarter’s grades compare? What’s due? | `get_school_summary` | Posted previous-quarter grades, available current-quarter marks, upcoming work, recent scored tests and quizzes, and Classroom missing flags. Each source has a check date. |
| What can the kids do with 20 minutes? | `find_kids_activities` | Activity and chore options from household playbooks filtered by time, materials, child, and adult help. |
| Where did we write that down? | `search_family_wiki` | Ranked sections from configured family wiki topics. Each result links to the original Markdown through an MCP resource. |
| What are we watching? | `get_viewing_activity` | Current Plex movie and TV sessions, recent playback history, and an optional Netflix profile export. |
| Is the kitchen display healthy? | `get_display_status` | Local pull publisher `/health` (delivery status, receipt age, active slot, battery mV, RSSI, and source errors) plus `madad://display/health` and `display.health_changed` events. |

## Family Clubhouse on a phone

The private Clubhouse shows the next family calendar event and a deck of illustrated ideas. Pick a name or **Together**, then choose a category. Swipe right to like or left to set an idea aside for the day. A second pass on a later day offers to hide the idea and optionally give a reason. **My picks** can return any idea to the deck. Picks follow the selected name between devices. These are household profiles that anyone with access to the page can select.

On the family Mac, build the dedicated web directory and start the loopback server. Publish the loopback server at its own private Tailscale Serve path.

```sh
env -u VIRTUAL_ENV uv --directory madad-mcp run --locked python build_clubhouse.py --ensure-server
clubhouse_port=18797
if [ -f artifacts/local/clubhouse-port ]; then read -r clubhouse_port < artifacts/local/clubhouse-port; fi
tailscale serve --bg --set-path=/clubhouse "http://127.0.0.1:$clubhouse_port"
```

Open `/clubhouse/` on this Mac’s tailnet HTTPS name. The existing calendar export job rebuilds an opted-in Clubhouse after each successful scheduled export and restarts the web server when needed. Wi-Fi or cellular with Tailscale connected works. The site serves only the kid-facing assets and their edition. Picker feedback stays in `artifacts/local/clubhouse-picks.sqlite3` on the Mac.

The page reads the MCP resource `madad://clubhouse/ideas`. It combines family walks, food leads and playbook activities. Share a link to the existing Drop shortcut with the note **family**, **family: a description**, or **#family a description** to include it on the next refresh. The original link opens from the card. The first three household selections were curated from BB and Wiki. A BB conversation alone does not add a card.

For local selections, `artifacts/local/clubhouse-picks.json` takes an array of objects with `group` (`go`, `make`, `eat`, or `shared`), `title`, `detail` and `source`. Optional `hint`, `url`, and `place` provide a short label, original link, and map search. Set `MADAD_CLUBHOUSE_PICKS` or `MADAD_CLUBHOUSE_CAPTURES` to override the respective sources. Optional `artifacts/local/clubhouse-players.json` lists picker names. All three local data files stay outside Git.

## See the family edition

Run these commands from the repository root. Both packages require Python 3.11 or newer.

```sh
uv --directory python sync --locked
uv --directory madad-mcp run --locked python preview.py
uv --directory python run reterminal publish \
  --feed ../artifacts/local/madad-mcp/feed.json \
  --preview ../artifacts/local/madad-mcp/preview
open artifacts/local/madad-mcp/family.html
```

The overview shows the school, activity, wiki and media results. The outing comparison links to venue details and directions. With the family sources configured, the preview has four kitchen pages in order: Now, Outings, School, and At home. School includes a due item or recent score. At home rotates a playbook activity and chore by local day. The command writes preview files locally. The active display keeps its separately configured publisher.

By default the preview searches the next seven days in New York and stops at the first date with a fit. Weekday searches use 3:30–7 p.m. and weekend searches use 10 a.m.–5 p.m. Set `--day YYYY-MM-DD`, `--start`, `--end`, or `--meal-minutes` to change it. Supply `--return-minutes 20` to reserve 20 minutes for returning without sharing a location. The optional `--departure-pin LAT LON` and `--return-pin LAT LON` send coordinates to the driving router. Use public landmarks with the default OSRM service, or configure your own router using `MADAD_ROUTER_URL`. The result says which legs were included. Traffic, parking, tickets and opening hours need a separate check.

## Family sources

- **Calendar and outing ideas.** Supply `--calendar /path/to/calendar.json` and optionally `--walks /path/to/family-outing-ideas.md`. The installed Treg CLI provides public discovery. `--offline-search` skips Treg and still queries official venue, routing, and certifier services.
- **School.** Supply `--school-config /path/to/school-sources.json` or save it in the private output directory. The JSON shape is `{"students":{"Student":{"grades":"grades.json","archive":"school","timezone":"America/New_York"}}}`. Relative paths resolve beside the config. Grades can be a dated archive or its display projection. The archive contains the existing dated Campus and Classroom exports. Choose `--student NAME` for multi-student setups. Installed clients use `MADAD_SCHOOL_CONFIG` and `MADAD_SCHOOL_READER` to call the existing `reterminal school-summary` CLI.
- **Wiki and kids’ playbooks.** The default root is `~/wiki/pages/madad`. Override it with `MADAD_FAMILY_WIKI`. Read `madad://wiki` for the directory or search by topic, such as `school`, `kids-activities`, `outings` or `food`. Read the page or section URI from a search result. To add a topic, point `MADAD_WIKI_TOPICS` to a JSON map such as `{"movies":["family-movie-ideas"],"kids-activities":["family-kids-training-playbook"]}`. This map replaces the default. The files stay in the wiki.
- **Source freshness.** Search and playback reads run when called. School data follows the separate school fetch. The wiki reads the current local files. The browser and ePaper previews are snapshots. The calendar export job refreshes the active household edition.

## Link Plex

Pass the server’s base or Plex Web URL to the preview once, for example with `--plex-server http://your-server:32400`. The preview remembers that setting locally. Then sign in from the repository root.

```sh
uv --directory madad-mcp run --locked madad-plex-connect
```

The command prints a first-party Plex sign-in link. Open it, approve **Madad MCP** and leave the command running until it reports the server access result. Madad saves approval before it tests the LAN connection. A later run rechecks the saved sign-in after a connection failure. The credential file is private to the current OS user and is tied to the configured server address. Its default location is `~/.config/madad-mcp/plex.json`. To choose a different location use `--plex-credential /private/path/plex.json` on the preview. Standalone installations can pass `--server` and `--credential-file` to the sign-in command. Use the server’s HTTPS address when available. An HTTP address sends the Plex token over the local network. [Plex sign-in protocol](https://forums.plex.tv/t/authenticating-with-plex/609370)

Ask “What’s playing now?” or “Which shows did we play recently?” The tool reports the server’s available movie and episode sessions and samples the most recent history entries. An administrator may see shared users. Set `MADAD_PLEX_ACCOUNT_ID` to restrict results to a specific numeric Plex account. When a profile is configured, At home can show its most recent title from the last seven days. Playback, paused playback, and dated history are distinct. Plex may require server-owner access for these endpoints. [Plex Media Server API](https://developer.plex.tv/pms/)

For another source, set `MADAD_NETFLIX_CSV` to a profile’s downloaded viewing-activity CSV. The adapter reads local rows with English `Title,Date` columns. The default date format is US month/day/two-digit year. Set `MADAD_NETFLIX_DATE_FORMAT` for another export format, such as `%d/%m/%Y`. Each source retains its own dates and access status. [Netflix viewing history](https://help.netflix.com/en/node/101917)

## Clients and writes

The preview generates a private `mcp-client.json` with this installation’s absolute executable and source paths. Use the `madad-mcp` entry in a stdio-capable host. The server also exposes `madad://outings/latest` for the last saved outing comparison. Local output and credentials belong outside version control.

The current eight tools are read-only. A native iPhone app could use the same tools through an authenticated Streamable HTTP service on the family Mac or server. That network service and write tools would be a separate build. For example, a future `save_movie` could add a family preference, whereas Plex would continue to supply actual playback. Give each write one owner and return its saved identifier so the phone can reread it. The server currently starts on demand over stdio.

Checked November 23, 2026. The official Python SDK is pinned at 2.3.0. Tests exercise current discovery and the November 2025 handshake, inspect tool schemas, and read resources over stdio. [Current MCP specification](https://modelcontextprotocol.io/specification/2026-07-28) · [Python SDK release](https://github.com/modelcontextprotocol/python-sdk/releases/tag/v2.3.0)

```sh
uv --directory madad-mcp run --locked python -m unittest -v
```
