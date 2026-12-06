# SmokeSense frontend

React + TypeScript + Vite. A California map (MapLibre) with a side panel, a typed API client generated from the PM-02 contract, and a mock mode that runs the whole app on the contract's fixtures with no backend.

Conventions (folders, naming, state) are in [docs/frontend.md](../docs/frontend.md); the API contract is in [docs/api.md](../docs/api.md).

## Run it

```bash
cd frontend
cp .env.example .env     # mock mode is on by default
npm install
npm run dev              # http://localhost:5173
```

Or with the whole stack: `make up` from the repo root.

## Settings (`.env`)

| Variable | Default | What it does |
|---|---|---|
| `VITE_USE_MOCKS` | `true` in `.env.example` | `true`: every API call is answered in the browser from `docs/api/fixtures` (a "Demo data" badge is shown). `false`: calls the real API. |
| `VITE_API_BASE_URL` | `http://localhost:8000` | Backend origin, e.g. local API-01 or staging. Paths already include `/api/v1`. |
| `VITE_MAP_STYLE_URL` | OpenFreeMap Positron | MapLibre basemap style. Free and keyless; OpenStreetMap attribution is shown on the map. |

Vite bakes these in when the dev server starts or the app is built, so after changing one, restart `npm run dev` or rebuild. Switching between mock mode, local API-01 and staging never needs a code change.

## Mock mode

[MSW](https://mswjs.io/) intercepts requests in the browser (`src/mocks/`). It loads only when `VITE_USE_MOCKS=true`, so production builds never download it.

To see the other UI states, add a parameter to the page URL:

- `?mock=slow`: every response waits 3 s (loading states)
- `?mock=error`: every response is a 500 `internal_error` (error states)

The "Demo data" badge also appears when the API itself is in mock mode (`/meta` `mock_mode`, set by API-01's `MOCK_MODE=true`).

Mock responses reject what the real API rejects:

- every endpoint that takes `bbox`: a malformed bbox or min > max returns `400 invalid_bbox`; a bbox entirely outside California returns `404 out_of_scope`
- `/forecast/point`: empty or non-numeric `lat`/`lon` returns `400 invalid_query`, as does passing both lat/lon and a ZIP, or neither; lat/lon outside California or a non-California ZIP returns `404 out_of_scope`; a point near the Mendocino National Forest fixture returns the "no forecast" case.

## The API contract: `npm run gen:api`

`docs/api/openapi.yaml` is the source of truth. `scripts/sync-api.mjs` generates two committed files from it:

- `src/api/types.ts`: TypeScript types for every path and schema (openapi-typescript)
- `src/mocks/fixtures.ts`: every `docs/api/fixtures/*.json`, each checked against its response type, so `npm run build` fails if a fixture and the spec disagree

They are committed because the frontend Docker build only sees `frontend/`. Never edit them by hand:

```bash
npm run gen:api     # after the contract in docs/api/ changes; commit the result
npm run api:check   # CI runs this and fails if the generated files are out of date
```

## Calling the API

Components never call `fetch`. They call a function from `src/api/` (`getMeta`, `getGridCells`, `getForecastGrid`, `getForecastPoint`, `getForecastMonitors`, `getActiveFires`, `getLatestPm25`), usually through `useApiQuery`:

```tsx
const meta = useApiQuery((signal) => getMeta(signal), "meta");
// The key decides when to refetch: build it from every input, e.g. `point:${lat},${lon}`.
if (meta.status === "loading") return <Spinner label="Loading…" />;
if (meta.status === "error") return <ErrorMessage title="…" message={meta.error.message} onRetry={meta.retry} />;
return <ForecastStatus meta={meta.data} />;
```

Production builds without `VITE_API_BASE_URL` call the API on the page's own origin (an API behind the same host), never `localhost`.

Every failure is an `ApiError` with the API's stable `code` (`out_of_scope`, `invalid_query`, …, or `network_error`) and a `message` that is safe to show.

## Map layers

`<MapView>` creates the map. Layers go inside it as children and get the loaded map from `useMap()` (null until the basemap has loaded). `<ForecastMap>` is the map with its layers; it is lazy-loaded, so anything that imports MapLibre belongs under it, not in `DashboardPage`.

- `ForecastGridLayer` (WEB-02): the `/grid/cells` polygons, added once per `grid_key`. Switching horizon only sets each cell's feature state from `/forecast/grid`, so it never refetches. Cells over `/meta` `low_confidence_dist_km` from a monitor are faded with a dashed outline; cells missing from a horizon are grey "no forecast".
- `MonitorLayer` (WEB-02): `/forecast/monitors` as circles for the selected horizon; a `fallback` forecast is hollow (lower confidence). Click for a popup.
- `SensorLayer` (WEB-03): `/observations/pm25/latest` as squares colored by AQI category (measured values are squares, forecasts circles). AirNow has a dark ring, PurpleAir a white one.
- `FireLayer` (WEB-03): `/fires/active` as near-black dots (red is an AQI color); `low` confidence is hollow.
- `WindLayer` (WEB-03): `/observations/wind/latest` as arrows at NWS stations, pointing where the wind blows (the API sends where it blows from) and sized by speed; calm is a bullseye. Icons are signed distance fields (`src/utils/sdfIcon.ts`), so one image takes any color.

- `LocationPicker` (WEB-04): a click on the map (not on a feature with a popup, and not a double-click zoom) asks `/forecast/point` for that spot and pins it.

The location card (`LocationSearch` + `PointForecastCard`) takes a ZIP (format checked in the browser; whether it is in California is the API's call), the browser's location, or a map click. Outside California, an unknown ZIP and a blocked location each get a plain-language message.

The point layers are always mounted once `/meta` has loaded and fill in as their data arrives, so they stack in a fixed order whatever loads first. Each layer is shown or hidden with the panel's layer control, which keeps its data. Data credits are in `src/constants/sources.ts` and in the map's attribution.

Colors and labels come from `/meta` `aqi_categories` (`src/utils/aqi.ts`); no threshold is hard-coded.

## Email alerts (WEB-05)

The UI half of `docs/alerts.md` (section 8):

- **In-app warning** (`AlertWarning`): on the location card while `/forecast/point` `cell.active_alert` is set. It states a risk within `horizon_hours`, not a category, so it never contradicts a card that shows Moderate. The API applies the cut-offs, so the frontend knows no threshold; the color and label come from `/meta`.
- **Sign-up form** (`AlertSignup`): under the location card, for the card's own location. Every accepted request shows the same "Check your email", so the form never reveals who has signed up. The address stays in component state, never in storage or logs.
- **Token pages** (`AlertTokenPage`): `/alerts/confirm#token=` and `/alerts/unsubscribe#token=`, opened from the emails (`?token=` also works). They take the token out of the address bar and POST it once. nginx serves them with `Referrer-Policy: no-referrer`.
- `src/api/alerts.ts` calls the three POST endpoints through `apiClient.POST`, typed from `openapi.yaml`.

In mock mode, try the token pages with a 43-character token: one starting with `already` is already confirmed, one starting with `expired` has expired, and anything malformed is an invalid link (`MOCK_ALERT_TOKENS` in `src/mocks/handlers.ts`).

## Checks

```bash
npm run lint        # oxlint
npm test            # component tests (Vitest + Testing Library, jsdom, mock-mode API)
npm run build       # type-check + production build
npm run api:check   # generated API files match docs/api/
```

Tests sit next to their component (`*.test.tsx`). API calls in tests are answered by the same MSW handlers as mock mode (`src/test/setup.ts`); override one with `server.use(...)`.
