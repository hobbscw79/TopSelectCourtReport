# Top Select Court Report

**Live site:** https://topselect.vbcourtreport.com/ (product page: https://vbcourtreport.com/)


Schedules, live results and pool/bracket pages for every team in a volleyball club, built from the OTTO EVENT / SportWrench public tournament data.

- `tools/club.json` holds everything club-specific: club name match, site title, logo, colors and optional coach schedules.
- `tools/clubsite.py scan` reads every event's entry list for the season and records the club's teams and divisions (`tools/data/registrations.json`).
- `tools/clubsite.py build tools/club.json .` writes the site: club home page, one page per team, and a page per team per tournament (a "schedule pending" page until pools are posted, then live results plus a pool & bracket page).
- `.github/workflows/update.yml` rebuilds every 20 minutes and rescans entry lists daily, then commits any changes. GitHub Pages serves the result.

To run it for another club, copy the repo, edit `tools/club.json`, replace the logo, and run a scan.
