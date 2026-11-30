# Affluences reservation API investigation

Investigated on 30 November 2026 using the public Italian website, with Biblioteca Liviano and the Padua libraries playlist as examples. This describes observed behavior, not an official API contract. Availability and configuration change; examples are snapshots.

## Findings

The website uses two public API hosts: `api.affluences.com` for sites and playlists, and `reservation.affluences.com` for reservation types and resource availability. The browser displayed the pages without signing in. Initial API responses were embedded in the server-rendered page in the `ng-state` script; the filtered availability URL below was observed as a browser fetch. No API key was visible in the URLs or needed to view the pages. Direct requests were subsequently tested: v4 site details and reservation availability returned HTTP 200; v3 playlist and search also returned HTTP 200 with the website server-side user agent. See request headers below.

The relevant hierarchy is **playlist → site → reservation type → resource → time slots**. A resource can be a seat, not necessarily a whole room. Liviano's type 1059 is a group of individual seats.

## Discovery

### Playlist

`GET https://api.affluences.com/app/v3/sites/playlists/152`

The embedded response had `data.id = 152`, `data.name = "Biblioteche di Padova"`, and `data.sites`, an array of 38 site UUIDs at the time of inspection. It includes Liviano's `5afe2d2a-8e6a-4b46-88f9-5597ab2b904a`. The playlist URL is https://affluences.com/it/sites?playlist_id=152.

The playlist page also received a response from `https://api.affluences.com/app/v3/sites`. Its `data` contains `page`, `max_size`, and `results`; site records include `id`, `slug`, `primary_name`, `secondary_name`, `time_zone`, `booking_available`, and location information. The observed response had nine results on page 1. This is a POST search endpoint; the request body and pagination are documented below. Some results are child sections, so do not assume every result is a top-level library.

### Site detail

`GET https://api.affluences.com/app/v3/sites/biblioteca-liviano`

This URL appeared in the reservation page's embedded responses, with a successful response wrapped in `data`. The slug identifies the site in the website URL. Liviano's UUID, observed in the page and reservation requests, is `5afe2d2a-8e6a-4b46-88f9-5597ab2b904a`. The v4 detail response explicitly exposes this as `data.id`; UUID lookup in place of the slug remains untested.

### Reservation types

`GET https://reservation.affluences.com/api/sites/{site_uuid}/infos`

The Liviano response contained `types` and `contact_email`. Each type has fields including `resource_type` (numeric ID), `localized_description`, `localized_subdescription`, `image`, `map`, `rank`, and `time_limit`. Names are localized in the observed Italian page; how language is selected on direct API calls was not established.

Examples from Liviano:

| Type | Description | Eligibility or detail shown |
| --- | --- | --- |
| 1059 | Piano 0 - sala lettura | Unipd users, seats 2–14 |
| 1060 | Piano 0 - Sala lettura | Unipd users, seats 19–48 |
| 1064 | Piano 1 - Sala lettura | Unipd users, seats 91–133 |
| 1067 | Piano 1 - Ponte | Unipd users, seats 137–165 |
| 1068 | Piano 0 - Sala Grande | Unipd users, seats 166–170 |
| 1206 | Ospiti | External users |
| 1208 | Research staff seats | Specific Unipd research categories |
| 1212 | Postazioni informatiche | Fixed PCs, all user categories |
| 3716 | Posti accessibili | Reserved for people with mobility disabilities |

Use the descriptions to help users choose eligible types; do not infer eligibility merely from a free slot.

## Filters and availability

### Available filter values

`GET https://reservation.affluences.com/api/sites/{site_uuid}/types/{type_id}/filters`

For Liviano type 1059, the embedded response contained:

- `resource_type_id`: `1059`.
- `open_days`: date strings, observed from `2026-11-30` through `2026-12-07`.
- `open_hours`: local start times in `HH:MM` format.
- `durations`: minutes, observed as `[30,60,90,120,150,180,210,240]`.
- `capacities`: observed as `[1]`.
- `resources`: objects with `resource_id` and `resource_name`.

The response URL embedded in the page did not expose query parameters; whether dates or other inputs affect this endpoint needs further testing. Treat its values as dynamic, not fixed rules for all sites.

### Resource availability

Observed browser fetch after selecting a starting time:

```text
GET https://reservation.affluences.com/api/resources/5afe2d2a-8e6a-4b46-88f9-5597ab2b904a/available?date=2026-11-30&start_hour=20:30&type=1059
```

`date` is `YYYY-MM-DD`; `type` is the resource type ID; `start_hour` is `HH:MM`. Selecting 20:30 showed slots starting at or after 20:30, not just slots starting exactly then. The unfiltered page's embedded response came from the same `/available` path, but its original query string was not recorded. Other API parameters for duration, capacity, and resource filtering have not been verified. The website itself offers these filters; do not assume their API parameter names.

The response was an array of resource objects. Relevant fields observed:

```json
{
  "resource_id": 109269,
  "resource_name": "Posto a sedere 10",
  "resource_type": 1059,
  "description": "Tavolo 3 - PIANO 0 TAVOLI TONDI",
  "capacity": 1,
  "site_timezone": "Europe/Rome",
  "granularity": 30,
  "time_slot_count": 8,
  "static_time_slot": false,
  "slots_state": "available",
  "hours": [
    {"hour": "19:30", "state": "available", "granularity": 30,
     "person_count": 0, "places_available": 1, "places_bookable": 1},
    {"hour": "20:00", "state": "available", "granularity": 30,
     "person_count": 0, "places_available": 1, "places_bookable": 1},
    {"hour": "20:30", "state": "full", "granularity": 30,
     "person_count": 1, "places_available": 0, "places_bookable": 0}
  ],
  "next_open_day": "2026-12-01",
  "next_available_day": "2026-12-01"
}
```

This is an abbreviated snapshot, not a current availability result. In the example the UI allowed a 19:30 start for up to one hour, but disabled 20:30 because it was full. `hours` entries also included a `reservations` array; other resource fields included `note_required`, user name/phone requirements, and min/max places. An available start alone does not establish that a longer continuous interval is bookable: check all needed consecutive slots and their bookable capacity, respecting gaps, site timezone, granularity, filter durations, and any resource-specific rules. The precise general meaning of `time_slot_count`, `static_time_slot`, and all possible states was not established. Treat client-side matching as a candidate search and recheck in the website before booking.

`next_available_day` and `next_open_day` are useful hints for a later search, but can change and should not be treated as a confirmed slot. Closed, unavailable, past, and empty results should be distinguished from request errors. Availability can change between a search and a reservation.

## Website handoff and reservation

The observed page link format is:

```text
https://affluences.com/it/sites/{slug}/reservation?type={type_id}&date={YYYY-MM-DD}
```

Selecting the starting-time filter added `&hour=20:30` to the page URL. This is a **website** parameter; the corresponding observed API parameter is `start_hour`. The filter is a lower bound, so a client should show the resource and exact start time for the user to select. A direct link that preselects an individual resource or duration was not verified.

On the examined page, clicking a seat's **Prenota** opened a summary showing the selected seat, date, start, and duration. It then requested an email address and acceptance of reservation conditions before enabling the final booking button. A later headless submission test is documented below; the email-confirmation and cancellation flows remain unverified. The summary URL alone did not contain the selected resource or time, so it should not be assumed to be a shareable deep link.

## Suggested CLI approach

1. Fetch playlist 152 and resolve its sites to names and slugs, checking pagination or individual site lookup first. Cache site/type metadata with an expiry.
2. Fetch each site's `infos` and expose type names and eligibility descriptions. Filter to suitable resources rather than searching restricted categories blindly.
3. For each chosen site, type, and date, retrieve availability with bounded concurrency. Use the tested `date` and `type` parameters; confirm other filters before relying on them.
4. Return only resources with enough consecutive bookable capacity for the requested interval, handling site-local time and supported durations. Show library, type, resource, date, start, duration, capacity, and a link to the website.
5. Recheck availability when opening a result; leave final booking to the website. Use reasonable request rates, cache slowly changing metadata, and handle non-200 responses and schema changes.

## Sources and limits

- [Liviano site](https://affluences.com/it/sites/biblioteca-liviano), [reservation types](https://affluences.com/it/sites/biblioteca-liviano/reservation), and [type 1059 for 30 November](https://affluences.com/it/sites/biblioteca-liviano/reservation?type=1059&date=2026-11-30).
- [Padua libraries playlist](https://affluences.com/it/sites?playlist_id=152).
- Endpoint paths and example fields were observed in the website's `ng-state` embedded API responses; the filtered availability query was observed in the browser's loaded resources. Initial responses report HTTP 200 in the embedded state. Direct requests subsequently confirmed playlist and search, v4 site details, and reservation availability; examples below describe the headers used.
- These endpoints are undocumented observations and can change. Rate limits, complete error schemas, full filter semantics, all booking rules, and the complete reservation confirmation and cancellation APIs remain unverified.


## Site search: requests and response types

This section combines direct HTTP tests with inspection of the public website JavaScript. The website uses the v3 base `https://api.affluences.com/app/v3` for search. Its client sets `x-service-name: website` and an `Accept-Language` header. Its server-side rendering code also sets `User-Agent: website-ssr`. Direct tests on 30 November 2026 succeeded with those three headers; a generic user agent produced HTTP 400 with `{"error":{"code":"error_invalid_device","message":"Invalid device"}}` on the tested v3 endpoints. These headers identify a public website client, not a documented authentication contract. Their future availability and the minimal required combination are unverified.

### Search sites

`POST /app/v3/sites`, JSON body. Verified example:

```sh
curl 'https://api.affluences.com/app/v3/sites' \
  -H 'x-service-name: website' \
  -H 'User-Agent: website-ssr' \
  -H 'Accept-Language: it' \
  -H 'Content-Type: application/json' \
  --data '{"playlist_id":152,"page":0,"search_query":"Liviano"}'
```

This returned one Liviano result in `data.results`, with `data.page: 1` and `data.max_size: 9`. Without `search_query`, `page: 0` returned nine results and response page 1; `page: 1` returned another nine and response page 2. Thus **the request page is zero-based while the response page observed is one-based**. The website increments the request page and stops when the result count is less than `max_size`; an exact multiple may require an extra request.

The website's request builder can include these optional fields:

| JSON field | Type / meaning |
| --- | --- |
| `search_query` | String, free-text site search. |
| `playlist_id` | Number, restrict to playlist. |
| `page` | Number, zero-based request page in tests. |
| `selected_categories`, `selected_services` | Arrays of numeric IDs; omitted when empty. |
| `latitude`, `longitude` | Numbers for geographic context. |
| `open_date`, `open_time` | Local date `YYYY-MM-DD` and time `HH:MM:SS`; website uses these for today, now, or a chosen opening time. |
| `subset` | Array included when nonempty; its semantics and element type were not established. |

Only playlist, page, and text were tested directly; the remaining body fields are derived from client code. Fields omitted by the builder should not be assumed mandatory.

A site result contains snake_case fields including `id` (UUID), `slug`, `parent` (nullable), `primary_name`, `secondary_name`, `concat_name`, `categories` (objects with numeric `id`, `name`, `name_plural`), `time_zone`, `lang`, `location` (coordinates and structured address), contact fields, `current_forecast`, `today_forecasts`, `children`, `services`, `infos`, `status`, `booking_available`, `booking_url`, and image URLs. Not every field is necessarily populated. Nested results can have a parent: use the parent information when constructing website paths rather than assuming `/sites/{slug}` always resolves.

### Other search endpoints

- `POST /app/v3/sites/filters` with `{}` returns `data.categories` and `data.services` arrays of numeric IDs and localized names. Directly tested with the headers above. For example, category 20 is university library and service 21 is study rooms. These are service labels, not a guarantee of available bookable rooms.
- `GET /app/v3/sites/search?q={encoded_query}` is used alongside site search for unfiltered text searches. Client code reads `data.categories` and `data.playlists`; no direct response was tested.
- `POST /app/v3/sites/map` takes the base search filters, and client code reads `data.center` and `data.results`. The map request omits the list pagination and text fields in the observed builder; its full behavior was not tested.
- The website's URL uses `categories`, `services` (comma-separated IDs), `open_datetime`, and `playlist_id`; these are page navigation parameters, not the JSON field names above. Search text was entered through the page's search box and filtered Liviano within the selected playlist.

## Full site page: v4 endpoints

The Liviano page embedded successful responses from the following GET endpoints under `https://api.affluences.com/app/v4/sites/biblioteca-liviano`. The objects below are wrapped in `data`. A direct request to the first endpoint also returned HTTP 200 using the headers described above; the others were inspected in the browser's server-rendered state.

| Path | Observed `data` shape and purpose |
| --- | --- |
| `/sites/{slug}` | `id`, `slug`, `primaryName`, `secondaryName`, `lang`, `timeZone`, `email`, `phone`, `websiteUrl`, `booking` (`hasBooking`, `bookingUrl`, `ticketUrl`), `publicationStatus`, `address`, `latitude`, `longitude`, `categories`, `pictures`, `pageLayout`, `parent`. Liviano's `booking.hasBooking` was true and `bookingUrl` null. |
| `/sites/{slug}/details` | `services` array of `{type, name}`, `guide`, and `infos` array of `{type, title, contentHtml}`. The HTML contained access rules and seat count; handle it as untrusted HTML. |
| `/sites/{slug}/live-data` | `status` with opening and closing flags and timestamps, `notices`, `liveAttendance` (`occupancy`, `flow`, `waitingTime`, `maxWaitingTime`), `todayForecasts`, and `forecasts`. Forecast entries include `hourRange`, occupancy or flow and evolution. Nulls and range shapes vary; one observed `hourRange` had only one timestamp. |
| `/sites/{slug}/timetables?weekOffset=0` | `startDate`, `endDate`, `entries` with `day`, `isToday`, `openingHours` (`openingHour`, `closingHour`), and `information`. Liviano's page showed the current week. Other offsets were not tested. |
| `/sites/{slug}/events` | Array; empty for Liviano in this snapshot. |
| `/sites/{slug}/children` | Array; empty for Liviano in this snapshot. |
| `/sites/{slug}/similar` | Array; empty for Liviano in this snapshot. |

The v4 responses use camelCase, whereas v3 search and reservation responses commonly use snake_case. Live attendance/forecast occupancy is a site-wide estimate or measurement and must not be used as proof that a particular seat or room is reservable. Query the reservation API for actual slot candidates.

### Direct availability example

A standalone GET returned HTTP 200 and a JSON array with this request, without login credentials:

```sh
curl 'https://reservation.affluences.com/api/resources/5afe2d2a-8e6a-4b46-88f9-5597ab2b904a/available?date=2026-12-01&type=1059' \
  -H 'x-service-name: website' -H 'Accept-Language: it' -H 'User-Agent: Mozilla/5.0'
```

This confirms the basic `date` and `type` request, not the minimal required headers or the validity of any other filters. A successful lookup creates no reservation.

## Headless reservation test (30 November 2026)

With the user's approval, a standalone Python HTTP client submitted a test booking for Liviano seat 12, 1 December, 09:00–09:30. It sent `POST https://reservation.affluences.com/api/reserve/109270` with JSON containing `auth_type: null`, `email`, `date`, `start_time`, `end_time`, `person_count: 1`, and null optional `note`, `user_firstname`, `user_lastname`, and `user_phone`. The request used `Content-Type: application/json`, `Accept-Language: it`, `x-service-name: website`, and a generic browser user agent, with no cookies or authorization token. It received HTTP 201 and `success: "reservation_confirm_request_send"`, with `user_validation: true`. The response also contained reservation identifiers and authentication/cancellation tokens, which should be treated as secrets.

The API response said the reservation must be confirmed from an email before it becomes effective. This demonstrates headless submission of a confirmation request, not completion of the email-confirmation step. The website's code also supports an optional trusted-device token and SSO for some configurations; those cases were not tested. No cancellation was executed because the cancellation endpoint was not established. The user should use the email's cancellation option if one is provided, or allow the unconfirmed request to expire. Its expiry time was not established. Availability and booking state should not be inferred solely from this response.

## Reservation filters query correction (30 November 2026)

Three paced direct curl requests against Beato Pellegrino type 470 confirmed:
no query and `?day=2026-12-01` both return HTTP 400 with
`missing_query_param_day`; `?date=2026-12-01` returns HTTP 200 with filter
values. The actual required query parameter is `date`, despite the error name.
