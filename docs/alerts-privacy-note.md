# Email alerts: privacy and ethics note (PM-07, #116)

Status: **draft for team review**. For the final report and the poster. Source of truth for the facts is `docs/alerts.md` §7 and §3; if they change, change this note. The sign-up form carries its own short text (`docs/alerts.md` §7, "Privacy note under the sign-up form").

## In one paragraph (poster)

SmokeSense can email you when our model expects smoke at your location to reach levels that are unhealthy for sensitive groups. To do that we store your email address and the location you chose: the 12.5 km grid square, plus your ZIP or a point rounded to about 1 km. Nothing else about you. You confirm by email first, every alert has a one-click unsubscribe link that deletes your data at once, and we delete everything after the project ends, by December 11, 2026. We never share it. Our forecasts are experimental model estimates, not official warnings.

## What we store

| Data | Detail |
|---|---|
| Email address | Trimmed and lower-cased. |
| Location | The forecast grid cell (12.5 km square), plus either the ZIP you gave or the point you picked rounded to 2 decimals (about 1 km). The exact point is never stored. |
| Subscription state | Pending or active, confirmation time, how many confirmation emails were sent in the last 24 h. |
| Token hashes | SHA-256 hashes of the confirm token and the unsubscribe token. The raw tokens exist only in the emails we send you. |
| Email log | One row per email attempt: which kind, sent or failed, how many attempts, when. A failure reason holds no address and no token. |

## What we do not store

Names, phone numbers, IP addresses, browser or device details, your exact location, raw tokens, or any account or password. There is no tracking in the emails: no images, no remote content, no tracking pixels, no link tracking.

## What we use it for

Only to send you SmokeSense smoke alerts for the location you chose. No marketing, no analytics on subscribers, no other emails. Confirmation is double opt-in: nothing is sent to an address until someone with access to that inbox clicks the confirmation link.

- At most one alert email per subscription per smoke episode, and at most one a day.
- Signing up again from the same address replaces the old location only after you confirm the new one.

## Who sees it

- **The team**, who run the project. We do not read subscriber data except to debug.
- **Our hosting**: the database (Neon) and the staging server hold the rows above while the project runs. They are processors for us, not recipients of the data for their own use.
- **No one else.** We do not sell, share or give subscriber data to any third party. In the demo, email goes to a capture inbox (Mailpit) on our own server and is **never delivered** to a real mail provider.

## Logs

- Email addresses are always masked in logs (like `t***@domain`).
- Tokens and URLs that carry them are never logged. Email links put the token after `#`, which browsers do not send to servers. The API masks the query string of its alert endpoints in access logs, and the alert pages send no `Referer`.

## How long we keep it

| Data | Kept until |
|---|---|
| Sign-up you never confirmed | Deleted automatically 48 hours after the last confirmation email (the confirmation link expires then). |
| Active subscription | Until you unsubscribe: the row, and its email log, is deleted immediately. |
| Everything, at the end | We delete every subscription and email-log row, and empty the capture inbox, before Senior Design Day and no later than December 11, 2026. There is no hosting after that, so nothing remains. The date and row counts are recorded in #116. |

## Your control

- Unsubscribe from the link in any email (or the one-click button your mail app shows). It works without signing in and deletes your email and location immediately.
- To change your location, unsubscribe and subscribe again; there are no accounts or manage pages.
- To ask us to delete your data sooner, unsubscribe, or contact the team.

## Ethics: what the alerts are and are not

- **Experimental estimate, not an official warning.** Every email, the sign-up form and the in-app banner say so. For official information, use AirNow.gov and your local air district and public health agency.
- **The model can be wrong.** It tends to under-predict heavy smoke, so we alert at a lower PM2.5 level for longer forecasts (cut-offs of 35.5 / 29.5 / 25.5 / 21.5 / 20.0 µg/m³ at 1 / 3 / 6 / 12 / 24 h). Some alerts will arrive for values below the official 35.5 µg/m³ line, and some real smoke will be missed. Grid values are blends of nearby monitor forecasts; where the nearest monitor is far away, the email says the forecast is lower confidence.
- **Do not rely on it for safety decisions.** Silence from SmokeSense does not mean the air is safe.
- **Minimal data by design.** We chose no accounts, one field (email), a coarse location and automatic deletion so that a student project holds as little personal data as possible.
- **Public map unchanged.** The statewide map and forecasts stay public and do not need an email.

## Checks before this goes in the report

- [ ] Team has read it (#116 deliverable: "reviewed by the team").
- [ ] Matches `docs/alerts.md` §7 and the sign-up form text (December 11, 2026; 48 h; 12.5 km, ~1 km).
- [ ] Claim "we never share" and the logging claims hold on the demo run (step 6 of #116).
- [ ] Teardown line from `scripts.teardown_alerts` pasted into #116 before the note says "deleted".
