# LeadLens — Semester 1 (working build)

LeadLens finds local businesses that have no website or a weak one, and gives a small agency's sales team a CRM to turn them into clients.

This is the real Django version of the Sem 1 prototype: real accounts and company workspaces, real OpenStreetMap searches, real website checks, and a database that keeps every event with a timestamp.

## What works

- **Company workspaces.** Sign up creates a company and makes you its Admin. Admins add Managers and Executives from Team & territories.
- **Roles enforced on the server.** Executives only see and edit their own leads. Only Managers and Admins can search, reassign, or change territories. Every query is scoped to the user's company, so one company can never see another's data (covered by tests).
- **Find leads.** Pick a business type and type any Indian city. LeadLens finds the city on OpenStreetMap, splits it into a 5×6 grid, searches each area with the Overpass API, merges duplicates (same phone, same OSM id, or same name within 150 m), and saves the businesses. The grid updates live while it runs.
- **Website checks.** Every business website is actually fetched: reachable or not, HTTPS with a valid certificate, mobile viewport tag, response time and page size. Each check is stored, so re-checking builds a history.
- **Add to CRM** with four assignment methods: by territory, round-robin, lowest workload, or a specific person.
- **Leads, lead page and pipeline.** Filter and search leads, export to CSV, bulk reassign. On a lead: change stage, value and follow-up; log calls, WhatsApp, emails, meetings and notes with an outcome. The first real contact automatically moves a lead from New to Contacted and records the time. Drag cards on the Kanban board to change stage.
- **Dashboard** with open leads, win rate, pipeline value, overdue follow-ups, and per-person performance including average time to first contact.
- **Audit log** (Admin) of sign-ins, searches, assignments, stage changes and exports, with IP addresses.
- **Optional Google Places** as a second source when you add an API key.

## Run it on your laptop

```bash
python -m venv venv
source venv/bin/activate            # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                # then edit HTTP_USER_AGENT with your email
python manage.py migrate
python manage.py seed_demo          # optional: PixelCraft Studio demo company
python manage.py createsuperuser    # optional: for /admin
python manage.py runserver
```

Open http://127.0.0.1:8000. Demo logins (password `leadlens123`): `anjali` (Admin), `rohan` (Manager), `priya` (Executive).

**Real data vs demo data.** With `SEARCH_PROVIDER=osm` searches hit the real OpenStreetMap servers; a full city takes 1 to 3 minutes because Nominatim allows one request per second. For a classroom demo with no internet, set `SEARCH_PROVIDER=demo`.

Run the tests: `python manage.py test tests`

## Project structure

```
accounts/      Organization, User (roles), Territory, AuditLog, sign-up, team page
prospecting/   Business, WebsiteCheck, SearchJob
  services/providers.py      OpenStreetMap, Google Places, demo data sources
  services/dedupe.py         duplicate detection and merging
  services/website_check.py  real HTTP/SSL/mobile checks
  services/runner.py         the grid search job
crm/           Lead, Activity, Assignment
  services.py                assignment methods and lead lifecycle rules
templates/     server-rendered pages (same design as the prototype)
tests/         isolation, assignment, lifecycle, search flow, page tests
deploy/        systemd, nginx and cron files for a Linux server
```

## Deploying (so you start collecting real data)

Any Ubuntu VPS works; Oracle Cloud's Always Free tier is enough.

```bash
sudo apt install python3-venv postgresql nginx certbot python3-certbot-nginx
sudo -u postgres createuser leadlens -P && sudo -u postgres createdb leadlens -O leadlens
git clone <your repo> ~/leadlens && cd ~/leadlens
python3 -m venv venv && ./venv/bin/pip install -r requirements.txt
cp .env.example .env    # set DEBUG=False, SECRET_KEY, ALLOWED_HOSTS, POSTGRES_*, SEARCH_RUNNER=worker
./venv/bin/python manage.py migrate && ./venv/bin/python manage.py collectstatic --noinput
sudo cp deploy/*.service /etc/systemd/system/ && sudo systemctl enable --now leadlens-web leadlens-worker
sudo cp deploy/nginx-leadlens.conf /etc/nginx/sites-available/leadlens
sudo ln -s /etc/nginx/sites-available/leadlens /etc/nginx/sites-enabled/ && sudo systemctl reload nginx
sudo certbot --nginx -d leadlens.yourdomain.in
```

Add the weekly website re-check from `deploy/crontab.txt`.

## Data captured for the Sem 3 paper

Every table that matters keeps timestamps rather than just the current state:

| Table | What it lets you study |
|---|---|
| `crm_lead` | `created_at`, `first_contact_at`, `closed_at`, final stage, value, lost reason |
| `crm_activity` | every call/message/meeting with outcome; every stage change with from/to |
| `crm_assignment` | which method assigned each lead, so methods can be compared |
| `prospecting_websitecheck` | website quality over time (HTTPS, mobile, speed) |
| `prospecting_searchjob` | raw vs merged counts per search, per city and category |
| `accounts_auditlog` | usage patterns, and the base for Sem 2 security features |

Example research question: *does the speed of first contact and the type of website gap predict whether a local business becomes a client?*

## Semester 2 plan (hooks already in place)

- Win-probability model (scikit-learn) trained on `crm_lead` + `crm_activity` + `prospecting_websitecheck`.
- Digital presence score from website checks plus PageSpeed Insights.
- AI pitch writer using an LLM API with the lead's details.
- Two-factor sign-in, login rate limiting, field encryption for phone numbers, and audit-log anomaly alerts.

## Before real users sign up

Add a privacy policy page, keep the OpenStreetMap attribution ("© OpenStreetMap contributors") visible, and follow the Nominatim and Overpass usage policies (one request per second, real contact in `HTTP_USER_AGENT`). Respect India's DPDP Act when contacting businesses.
