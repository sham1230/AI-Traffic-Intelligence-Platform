# AI Traffic Intelligence Platform

An AI-powered daily digest that delivers personalized traffic updates based on user location and preferences. The platform integrates official traffic feeds from local news sources, leveraging three LLM agents to filter, prioritize and summarize relevant incidents before generating personalized reports. The solution applies foundational concepts in AI system development, such as prompt design, context sharing, guardrails, LLM evaluation, and basic AI governance.
# Demo Preview

| | |
| :---: | :---: |
| <img width="587" height="510" alt="Screenshot 2026-12-18 at 6 17 58 PM" src="https://github.com/user-attachments/assets/aebe3406-4987-4dcd-ae34-1284aa06b511" />
| <img width="587" height="510" alt="Screenshot 2026-12-18 at 6 18 23 PM" src="https://github.com/user-attachments/assets/f955c5cc-e699-487f-9d29-9b0100fc552a" />|



# How it Works
1. Ingest: Each source is fetched and stored, a failing source is reported and skipped
2. Curator agent: Decides which items matter to the reader, ranks them and flags conflicts
3. Digest agent: Writes the report, group by highway or region, citing its sources
4. Email Agent: Writes only the subject, greeting and introduction
5. Audit: Every run, including failed ones, is recorded in table

# Project Layout
```text
app/
│
├── config.py              # Every setting and tunable; .env is loaded here only
├── extract/               # News1 (CBC), news2 (CityNews), news3 (Ontario 511), shared RSS code, typed records
├── database/              # SQLAlchemy models, session handling, repository (all queries)
├── profiles/              # The reader's preferences
├── agent/
│   ├── prompts.py         # Versioned system prompts
│   ├── schemas.py         # Every Pydantic input/output contract
│   ├── context.py         # What each agent is shown
│   ├── llm.py             # Call Model
│   ├── guardrails.py      # Checks model output against its input
│   ├── curator_agent.py
│   ├── digest_agent.py
│   └── email_agent.py
├── services/              # Ingest (shared by the three source services), digest pipeline, email rendering and Gmail delivery, run pipeline and scheduler
├── templates/             # The email (HTML and plain text)
└── docker/
    └── docker-compose.yml
main.py                    # Command-line entry point
tests/                     # Unit tests, service tests and evaluation scenarios
```

# Setup
* Docker Desktop (for PostgreSQL, and optionally the whole app)
* Python 3.12 or later
* Credentials:
    * Anthropic: sign in with ant auth login, or create an API key in the Claude Console and set ANTHROPIC_API_KEY.
    * Ontario 511: register at https://511on.ca/my511/register, then request a key at https://511on.ca/developers/doc.
    * Gmail: an App Password (Google Account → Security → 2-Step Verification → App passwords).
## 1. Configure
```ruby
cp .env.example .env
```
Fill in .env
## 2a. Run in Docker
```ruby
docker compose -f app/docker/docker-compose.yml up -d --build
```
## 2b. Run Locally
```ruby
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
docker compose -f app/docker/docker-compose.yml up -d db
.venv/bin/python main.py create-tables
```


