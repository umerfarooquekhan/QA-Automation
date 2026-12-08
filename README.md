# Proofrun

**Paste a URL. Get a tested app.**

Proofrun is an AI QA platform for web apps. Give it a staging URL and a test account: AI agents explore every page
like a real user, write the test plan, run the tests in real browsers and show you the proof for every result.

---

## What it does

| Step | What happens |
|---|---|
| **1. Explore** | An agent opens the site in a real browser, logs in with the test account and visits every page it can reach (links, menus behind clicks, public pages first). |
| **2. Write tests** | For every page the AI writes test cases: positive, negative and validation cases, each with steps, checks and an expected result. |
| **3. Review the plan** | You see all tests in a test plan, keep or remove any, and edit expected results. |
| **4. Run** | The tests run in parallel real browsers. The first run of a test is done by the AI agent and its checks are proven; later runs replay the recording without the AI. |
| **5. Report** | What passed, what failed and why, with screenshots, video and a Playwright trace for every result. Downloadable as PDF. |

**Built in**

- **Human in the loop**: when an OTP, captcha or bot check appears, the agent pauses and alerts you; you finish the step in the live view inside the app and the agent carries on.
- **Safe by design**: the agent never deletes, buys or logs out, and never clicks words you add to the "never click" list. Production environments are blocked.
- **AI assistant**: a chat in the app that explains results and test plans, and proposes new tests or changes. Nothing changes until you click Apply.
- **Accounts and credits**: sign up, log in, free credits for new accounts, and every user sees only their own workspace and history.
- **Secrets stay secret**: account passwords are stored as scrypt hashes; the test-site password is encrypted and deleted when the run ends. Passwords never reach the AI or the logs.

---

## How it works

```mermaid
flowchart LR
    W[Web app<br/>React + Vite] -->|REST / live events| A[API<br/>FastAPI]
    A --> M[(MongoDB)]
    K[Worker] --> M
    K -->|Playwright| B[Real browsers]
    K -->|LLM| D[DeepSeek API]
    B --> S[Target website<br/>staging]
    K --> F[Evidence<br/>screenshots, video, traces]
```

- The **API** creates runs and executions, serves results and reports, and handles accounts and credits.
- The **worker** picks queued jobs, drives the browsers, talks to the AI and writes everything to MongoDB.
- The **web app** shows runs live, the test plan, executions, reports and the assistant.

---

## Tech stack

| Part | Technology |
|---|---|
| Backend | Python 3.13, FastAPI, Uvicorn, Pydantic |
| Browser automation | Playwright (Chromium) |
| AI | DeepSeek through an OpenAI-compatible client |
| Database | MongoDB |
| Frontend | React 19, Vite, Tailwind CSS 4, TanStack Query |
| Tests | pytest, mongomock, httpx |

---

## Project structure

```
api/          FastAPI app: routes, services (accounts, credits, reports), worker, assistant
core/         Shared pieces: browser session, login, blockers (OTP / captcha), LLM client, vision
explorer/     Phase 1: crawler, page snapshot, link and click discovery, safety rules
generation/   Phase 1: test case generation, schema and quality rules
executor/     Phase 2: AI agent, replay runner, checks (assertions), judge
storage/      MongoDB store and CSV / JSON export
web/          React web app and the landing page (web/public/landing)
scripts/      Command line tools: run_crawl.py, run_execute.py, demo_site.py, test_crawler.py
data/         Local evidence (screenshots, videos, traces) - not in git
```

---

## Getting started

### Requirements

- Python 3.13
- Node.js (a current LTS version) and npm
- MongoDB (local, or a MongoDB Atlas connection string)
- A DeepSeek API key

### 1. Backend

```bash
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1      macOS / Linux: source .venv/bin/activate
pip install -r requirements-api.txt
playwright install chromium
```

### 2. Settings

```bash
copy .env.example .env          # macOS / Linux: cp .env.example .env
```

Open `.env` and fill in at least:

| Setting | What it is |
|---|---|
| `DEEPSEEK_API_KEY` | Your DeepSeek API key |
| `MONGODB_URI` | `mongodb://localhost:27017` or your Atlas connection string |
| `APP_SECRET_KEY` | Encrypts test-site passwords. Generate once: `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` |
| `AUTH_REQUIRED` | `1` = accounts and login (default), `0` = one local workspace without login |
| `OWNER_EMAIL` | Your email: signing up with it keeps the runs made before accounts existed |
| `FREE_SIGNUP_CREDITS` | Credits a new account starts with (1 credit = 1 page explored or 1 test run) |

All other settings are explained in `.env.example`.

### 3. Web app

```bash
cd web
npm install
```

### 4. Run it

Three terminals, each in the project folder with the virtual environment active:

```bash
uvicorn api.main:app --port 8000      # API
python -m api.worker                  # worker: runs the agents
cd web && npm run dev                 # web app on http://localhost:5173
```

Open **http://localhost:5173**, create an account and start your first exploration.

### Command line (optional)

```bash
python scripts/run_crawl.py https://staging.example.com --username me --max-pages 10
python scripts/run_execute.py --run <run_id>
```

---

## Tests

```bash
pytest                                # needs a running MongoDB
TEST_MONGO=mongomock pytest           # in-memory database, no MongoDB needed
python scripts/test_crawler.py        # end-to-end crawler checks on a local demo site
```

---

## Use it responsibly

Run Proofrun only on websites you own or are allowed to test, and on staging or test environments. The agent fills
in forms with test data, so do not point it at production.

---

## License

All rights reserved. This code is proprietary; no permission is given to copy, use or distribute it without written
permission from the owner.
