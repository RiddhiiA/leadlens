# LeadLens

**Bring hidden clients into focus.** LeadLens finds local businesses that have no website, or a weak one, and helps a web agency contact them and track them through to a sale.

MCA capstone project by Riddhi Agrawal, TIMSCDR (2026–2028). Guide: Sonu Gupta.

## Semester 1 build (this version)

The app runs in **Semester 1 mode** by default (`LEADLENS_PHASE=1`): one login per company, simple screens, and two AI helpers.

- **Sign up and log in.** Sign up creates your company workspace. Each company only ever sees its own data.
- **Find leads.** Pick a business type and type any Indian city. LeadLens finds the city on OpenStreetMap (Nominatim, with Photon and a built-in city list as fallbacks), splits it into a 5×6 grid, searches each area with the Overpass API, merges duplicates (same phone, same OSM id, or same name within 150 m), and shows the businesses live as they arrive.
- **Website checks.** Every website listed is really fetched: does it open, is HTTPS valid, is it mobile-friendly, how fast is it. Result labels: No website, Down, Not secure, Not mobile-friendly, OK.
- **Leads.** Add businesses to your lead list, filter and search them, export CSV. On a lead: change stage, value and follow-up date; log calls, WhatsApp, emails and meetings. The first contact moves a lead from New to Contacted automatically.
- **AI pitch writer.** On any lead, choose WhatsApp or Email and Friendly or Formal, press *Write pitch*, edit the text, then *Copy*, *Open in WhatsApp* (wa.me link with the message filled in) or *Open in email*. *Mark as sent* logs it on the timeline.
- **AI website report.** *Explain website* turns the technical check into two or three plain sentences a salesperson can say on a call.
- **Dashboard** with open leads, win rate, pipeline value and overdue follow-ups.

### How the AI works

`crm/ai.py` builds a prompt from **public details only** (business name, type, area, Google rating, website address and our check result) and sends it to the Google Gemini API. Phone numbers and emails are never sent. If no `GEMINI_API_KEY` is set, or the API fails, the same buttons use built-in templates, so the demo always works.

Get a free key at https://aistudio.google.com/apikey and put it in `.env` (locally) or in Render's environment settings (online). Never commit it.

### Semester 2 features are already in the code, switched off

Team roles (Admin, Manager, Salesperson), territories and the four assignment methods, Kanban pipeline, reassigning and the audit log are built but hidden. Set `LEADLENS_PHASE=2` to turn them on. While the phase is 1 those pages return "not found" and their links and controls are hidden.

## Run it on your laptop

```bash
python -m venv venv
source venv/bin/activate            # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                # Windows: copy .env.example .env  — then add your email and Gemini key
python manage.py migrate
python manage.py runserver
```

Open http://127.0.0.1:8000 and sign up.

**Real data vs demo data.** With `SEARCH_PROVIDER=osm` searches use the real OpenStreetMap servers; a full city takes 1 to 3 minutes. For a classroom demo with no internet, set `SEARCH_PROVIDER=demo`.

Run the tests (50 tests): `SEARCH_PROVIDER=demo python manage.py test tests`

## Put it online free (Render)

`render.yaml` describes a free web service plus a free PostgreSQL database.

1. Push this folder to a GitHub repository (`.env` and `db.sqlite3` are ignored, so no secrets or local data go up).
2. On https://render.com sign in with GitHub, then **New → Blueprint**, pick the repository, and press **Apply**. When asked for `GEMINI_API_KEY`, paste your key (or leave it empty for templates).
3. After the build finishes, the app is live at `https://leadlens-xxxx.onrender.com`. Sign up there.

Free-plan limits to know before a demo:
- The app sleeps after 15 minutes without visitors; the first visit after that takes about a minute. Open it a few minutes before presenting.
- Render's free PostgreSQL expires 30 days after it is created (you can delete it and create a new one, or point `DATABASE_URL` at another free Postgres such as Neon).
- A search stops if the app goes to sleep in the middle of it; keep the page open while it runs.

## Safety measures already in place

- Every query is scoped to the user's company (covered by tests).
- The website checker refuses private and internal addresses, including after redirects, so a public server cannot be tricked into reading its own network.
- `DJANGO_DEBUG=False` online, secure cookies, a generated secret key, and the app refuses to start in production with the development key.
- OpenStreetMap usage policy: one request per second and a real contact email in `HTTP_USER_AGENT`. Keep "© OpenStreetMap contributors" visible.

## Project structure

```
accounts/      Organization, User (roles), Territory, AuditLog, sign-up, team page
prospecting/   Business, WebsiteCheck, SearchJob
  services/providers.py      OpenStreetMap, Google Places, demo data sources
  services/dedupe.py         duplicate detection and merging
  services/website_check.py  real HTTP/SSL/mobile checks with private-address guard
  services/runner.py         the grid search job
crm/           Lead, Activity, Assignment
  ai.py                      AI pitch writer and website report (Gemini + templates)
  services.py                assignment methods and lead lifecycle rules
templates/     server-rendered pages
tests/         isolation, assignment, lifecycle, search, AI, Semester 1 mode, SSRF guard
deploy/        systemd, nginx and cron files for a Linux server (optional)
build.sh, render.yaml        free hosting on Render
```

## Data captured for the Semester 3 paper

| Table | What it lets you study |
|---|---|
| `crm_lead` | `created_at`, `first_contact_at`, `closed_at`, final stage, value, lost reason |
| `crm_activity` | every call/message/meeting with outcome; every stage change |
| `crm_assignment` | which method assigned each lead (Semester 2) |
| `prospecting_websitecheck` | website quality over time (HTTPS, mobile, speed) |
| `prospecting_searchjob` | raw vs merged counts per search, per city and category |

Respect India's DPDP Act when contacting businesses.
