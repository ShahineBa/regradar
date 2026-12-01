# RegRadar — Multi-agent regulatory impact radar

> Built in one day at the **Deloitte × Google Cloud Hackathon** (Paris, November 2026).

When a new French law is passed or debated in Parliament, advisory teams spend days reading it and working out which clients are affected. **RegRadar does it in minutes**: six AI agents read the text, translate it into plain language, measure the real impact on each client's business model, estimate the fine for non-compliance, and alert the right team in a dashboard.

## How it works

```mermaid
flowchart LR
    A[Assemblée nationale<br/>& Sénat open data] --> B[1. Watch]
    B --> C[2. Legal translator]
    C --> D[3. Business analyst<br/>impact score /5]
    D --> E[4. Costing<br/>fine & compliance cost]
    E --> F[5. Critic<br/>checks sources & maths]
    F --> G[6. Alert]
    G --> H[Dashboard]
    CL[(Client database)] --> D
```

| Agent | Role |
|---|---|
| **Watch** | Reads the bill, its stage in Parliament and its likely timeline |
| **Legal translator** | Extracts obligations and rewrites them in plain language, citing the article |
| **Business analyst** | Knows each client's business model, decides if it is affected and gives an impact score from 1 to 5 |
| **Costing** | Computes the maximum fine (from the text itself) and the compliance cost |
| **Critic** | Re-checks article references, thresholds and calculations, and gives a confidence score |
| **Alert** | Creates a prioritised alert for the relevant team, with an auditor-independence flag when needed |

The agents run in sequence with Google ADK (`SequentialAgent`); each one writes its JSON output to the shared session state for the next.

## Guardrails

- **No unsourced legal claim**: every obligation must cite an article of the text provided as input.
- **Critic agent**: re-computes every figure and flags uncertain points for an expert.
- **Human in the loop**: alerts inform the team; nothing is sent to a client automatically.
- **Auditor independence check**: clients audited by the firm are flagged instead of receiving a commercial proposal.
- **Data**: client data is fictitious; laws come from official open data (data.assemblee-nationale.fr, data.senat.fr).

## Tech stack

- **Google ADK** (Agent Development Kit) for multi-agent orchestration
- **Gemini** on **Vertex AI**
- **FastAPI** backend with Server-Sent Events to show agents working live
- Web dashboard (Tailwind)
- Built with **Google Antigravity** (agentic IDE)

## Run locally

```bash
git clone https://github.com/<your-username>/regradar.git
cd regradar
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env          # fill in your GCP project
gcloud auth application-default login

python precompute.py          # analyse the laws in data/textes.json
uvicorn main:app --reload     # open http://localhost:8000
```

To test the agents alone: `adk web`.

## Project structure

```
regradar_agent/  ADK agents (6 LlmAgent + SequentialAgent)
pipeline.py      runs the agents and merges their outputs into impacts and alerts
main.py          FastAPI API + live analysis stream
precompute.py    batch analysis of all laws
static/          dashboard
data/            fictitious clients, laws, generated impacts
Dockerfile       container image for Cloud Run
```

## Team

Hackathon team: Mohammed El Houcine Ayoubi, Corentin Fuller, Badis Aourtilane, Mathis Bergé, Enzo Liberatore and **Shahine Baroudi**.

**My role:** I designed and built the technical side — the six-agent architecture, the data model, the impact scoring grid, the API and the dashboard — and added the security and auditor-independence guardrails.

## Disclaimer

Hackathon prototype. Client companies are fictitious and the output is not legal advice. Not affiliated with or endorsed by Deloitte or Google.
