<p align="center">
  <img src="docs/images/banner.svg" alt="Multi-Agent AI OSINT" width="100%">
</p>

<p align="center">
  <b>A team of AI agents from many free providers that researches a topic in parallel<br>and delivers a report in which every fact links to its source.</b>
</p>

<p align="center">
  <img alt="Python 3.10+" src="https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white">
  <img alt="AI providers" src="https://img.shields.io/badge/AI%20providers-19-F0B341">
  <img alt="Tests" src="https://img.shields.io/badge/tests-42%20passing-62C391">
  <img alt="Core dependencies" src="https://img.shields.io/badge/core%20dependencies-1-13293F">
  <img alt="Runs locally" src="https://img.shields.io/badge/runs-locally-2C4968">
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#web-interface">Web interface</a> ·
  <a href="#deploy-to-render">Deploy</a> ·
  <a href="#configuration">Configuration</a> ·
  <a href="#extending">Extending</a> ·
  <a href="#responsible-use">Responsible use</a>
</p>

<p align="center">
  <img src="docs/images/live.png" alt="Live view: each research task is a room on a floor plan; active rooms are highlighted while agents work" width="100%">
</p>

## Why this exists

A single chatbot answer is hard to trust. It is one model, from memory, with no sources. Multi-Agent AI OSINT treats research as teamwork instead:

- **Many models, one team.** Groq, Gemini, Mistral, OpenRouter, Cerebras and 14 more providers sit behind one adapter layer. Free tiers are small, so the router spreads the work and switches to another model the moment one hits a rate limit.
- **Real sources, not model memory.** Agents search the web, open pages and read registries. A fact is accepted only if its source URL actually appeared in that agent's tool results; anything else is discarded as a hallucination.
- **Shared knowledge.** Every agent writes to one knowledge base. Duplicate facts are merged, a second independent source raises a fact's confidence, and agents see what the team already found and searched.
- **Cross-checked.** A verifier opens each fact's source and asks a model from a *different* provider (whenever one is available) whether the text really supports the claim.
- **An answer first.** If you ask a question, the report opens with a short, cited answer before the full analysis.

## Features

| | |
|---|---|
| **Parallel agents** | 4 to 20 agents work at once, each in its own "room" (sub-task) |
| **19 AI providers** | One OpenAI-compatible adapter covers most of them; new ones are a few lines of YAML |
| **Automatic fallback** | Per-model rate counters, cooldowns on HTTP 429, auto-disable on bad keys or retired models |
| **Model discovery** | `sync` asks each provider for its current models, tests them and keeps the ones that work |
| **10 research tools** | Web search, page reader, news (GDELT), Wikipedia, GitHub, Wayback Machine, RDAP, DNS, Certificate Transparency |
| **Resilient search** | SearXNG → Tavily → Exa → Brave → Jina → DuckDuckGo, tried in order of the keys you have; pages that block bots fall back to Jina Reader and Firecrawl |
| **Reliability ratings** | Every fact is rated with the NATO Admiralty Code (A1 to F6) |
| **No duplicate work** | Shared cache for LLM calls and tool results, de-duplicated tasks, searches and URLs |
| **Hard stop conditions** | Budgets for LLM calls, tool calls, tasks, depth and time, plus room saturation |
| **Web interface** | Live floor-plan view, reports, fact explorer with filters, provider management |
| **Sensitive mode** | Uses only providers that do not keep submitted data for training; local Ollama / LM Studio supported |
| **Offline demo** | `python -m osint demo` runs the whole pipeline with fake providers, no keys or internet |
| **One-click hosting** | `render.yaml` deploys it to Render behind a password; keys stay in Render's environment settings |

## How it works

```mermaid
flowchart LR
    U([Topic or question]) --> G{Gate}
    G -->|not allowed| X([Stopped])
    G --> C[Coordinator<br/>splits into rooms]
    C --> B[(Task board)]
    B --> AG
    subgraph AG [Agents working in parallel]
        direction TB
        A1[Agent 1] ~~~ A2[Agent 2] ~~~ A3[Agent N]
    end
    AG <-->|search, read| T[[Tools]]
    AG --> KB[(Shared<br/>knowledge base)]
    AG -.->|new leads| C
    KB --> V[Verifier]
    V --> R[Analyst]
    R --> OUT([Short answer<br/>and cited report])
```

1. **Gate** classifies the request (organization, event, technology, domain, public figure, general) and picks source languages. Requests that target private individuals are stopped.
2. **Coordinator** turns the topic into non-overlapping rooms using templates from `config/room_templates.yaml`. For a question, the coordinator is instructed to open a `direct_answer` room first.
3. **Agents** take rooms from the task board. Each one plans its next step, calls a tool, reads the result and repeats, then reports facts with URL and quote, plus leads for other agents.
4. **Coordinator** filters new leads by relevance, depth and saturation, and adds the good ones to the board.
5. **Verifier** opens the sources of the least-supported facts and has another provider's model check them.
6. **Analyst** writes the report from the knowledge base only, citing fact IDs like `[F3]`.

Each step is a JSON action, so agents work with any chat model, including ones without native tool calling.

Every model call goes through the **model router**. It picks a model whose tier suits the role, skips models that are cooling down or over their limits, spreads load across providers, and on an error moves the same request to the next model.

## Quick start

**Requirements:** Python 3.10 or newer and at least one free API key (Groq, Gemini or Cerebras are the quickest to get).

### Windows: double-click

| File | What it does |
|---|---|
| `1_check.bat` | Installs Python 3.12 via winget if it is missing, installs packages, finds working models, tests them |
| `3_web.bat` | Starts the web interface and opens it in your browser |
| `2_research.bat` | Runs a research from the console without the browser |

### Any OS: terminal

```bash
git clone <repository-url>
cd <repository-folder>

python -m pip install -r requirements.txt
cp .env.example .env              # Windows: copy .env.example .env
# open .env and paste at least one API key

python -m osint demo              # offline check: no keys or internet needed
python -m osint sync              # discover and test the models your keys can use
python -m osint web               # web interface at http://127.0.0.1:8765
```

Or straight from the terminal:

```bash
python -m osint research "Renewable energy projects in Azerbaijan" --mode quick
python -m osint research "example.com" --lang en
```

Reports are saved to `reports/` as Markdown and JSON.

## Web interface

`python -m osint web` serves the interface on `127.0.0.1`, so by default it is not reachable from other devices. To put it online, see [Deploy to Render](#deploy-to-render).

| Research | Report |
|---|---|
| <img src="docs/images/home.png" alt="Start screen with the topic box, mode, report language and sensitive-topic option"> | <img src="docs/images/report.png" alt="Report view with the short answer card on top"> |
| **Fact explorer** | **Models and providers** |
| <img src="docs/images/facts.png" alt="Fact table with reliability filters, quotes and source links"> | <img src="docs/images/providers.png" alt="Provider cards with status, models and the Find working models button"> |

- **Research:** topic, mode (quick, standard, deep), report language and sensitive mode.
- **Live:** the floor plan. Every task is a room; it lights up while an agent works and shows the agent's last steps and the models it used. Facts stream into the side panel with their ratings, next to a running log.
- **Reports:** every past run; open one to see its short answer, full report, filterable fact table and rooms. Click a citation like `F3` to jump to the fact. Download as Markdown or JSON.
- **Models:** which providers are active, their models, and a button that re-discovers working models.

## Deploy to Render

<a href="https://render.com/deploy?repo=https://github.com/Hekimovraiz/multi-agent-ai-osint"><img src="https://render.com/images/deploy-to-render-button.svg" alt="Deploy to Render"></a>

The repository includes a [Render Blueprint](render.yaml), so you can run the web interface online.

1. Click the button above, or in the [Render Dashboard](https://dashboard.render.com) choose **New → Blueprint** and select this repository.
2. Render asks for the API keys listed in `render.yaml`. Fill in the ones you have. You can add more later under the service's **Environment** tab, using the same names as in `.env.example`.
3. After the first deploy, open **Environment** and copy `OSINT_PASSWORD`. Render generates it at random; you can replace it with your own (12 characters or more).
4. Open the service URL. The browser asks for a login: enter any user name and that password.

How hosting differs from running locally:

- **A password is mandatory.** The server refuses to start on a public address without `OSINT_PASSWORD`, because anyone who can reach it could spend your API quotas.
- **Free instances sleep.** A free Render web service spins down after 15 minutes without traffic and takes about a minute to wake up.
- **Storage is temporary.** The free filesystem is reset on every restart, redeploy or spin-down, so past runs disappear. Download reports you want to keep.
- **Models are re-discovered on start.** `OSINT_AUTO_SYNC=1` runs model discovery each time the service starts.

To run the same mode anywhere else, bind to all interfaces and set a password:

```bash
OSINT_PASSWORD="a-long-random-password" python -m osint web --host 0.0.0.0 --port 8080 --no-browser
```

## Command line

| Command | Description |
|---|---|
| `python -m osint research "<topic>"` | Run a research. Options: `--mode quick\|standard\|deep`, `--workers N`, `--lang en`, `--sensitive`, `-v` |
| `python -m osint web` | Start the web interface. Options: `--port` (default `$PORT` or 8765), `--host` (default 127.0.0.1; `0.0.0.0` for hosting, requires `OSINT_PASSWORD`), `--no-browser` |
| `python -m osint sync [provider]` | Fetch each provider's current models, test them, save the working ones |
| `python -m osint check [provider]` | Send a test request to every configured model |
| `python -m osint providers` | Show which providers are active and which keys are missing |
| `python -m osint models <provider>` | List the models a provider offers right now |
| `python -m osint runs` | List past research runs |
| `python -m osint report <run_id>` | Regenerate the report of a past run |
| `python -m osint demo` | Full offline run with fake providers and tools |

## Configuration

All configuration lives in `config/` and `.env`. No code changes are needed for everyday use.

### API keys (`.env`)

Copy `.env.example` to `.env` and fill in what you have. Empty keys are skipped.

| Type | Providers |
|---|---|
| **AI, free tier** | Groq, Google Gemini, Cerebras, OpenRouter, Mistral, GitHub Models, SambaNova, NVIDIA, Hugging Face, Cohere |
| **AI, signup credits** | Together, Fireworks, DeepInfra, Hyperbolic, Novita, AIML API, DeepSeek |
| **AI, local** | Ollama, LM Studio (set `enabled: true` in `config/providers.yaml`) |
| **Search and reading** | Tavily, Exa, Brave, Jina, Firecrawl, SearXNG (self-hosted). DuckDuckGo works without a key. |

### Modes (`config/settings.yaml`)

| Mode | Agents | LLM calls | Tool calls | Tasks | Lead depth | Time limit |
|---|---|---|---|---|---|---|
| `quick` | 4 | 80 | 100 | 12 | 1 | 8 min |
| `standard` | 8 | 300 | 400 | 40 | 2 | 25 min |
| `deep` | 20 | 1200 | 1500 | 150 | 3 | 90 min |

### Model cards (`config/providers.yaml`)

Each model has a card that the router uses to pick it:

```yaml
groq:
  adapter: openai_compat
  base_url: https://api.groq.com/openai/v1
  api_key_env: GROQ_API_KEY
  models:
    - {name: openai/gpt-oss-120b, tier: 1, rpm: 10, rpd: 1000, json_mode: true, trains_on_data: false}
```

- `tier`: 1 = strong (coordinator, analyst), 2 = medium, 3 = fast. Each role prefers a tier and falls back to the others.
- `rpm` / `rpd`: requests per minute / per day, so the router stays under free-tier limits.
- `trains_on_data`: providers marked `true` are skipped in sensitive mode.

Free model names change often. `python -m osint sync` writes the models that currently work to `config/models_discovered.yaml`, which overrides the list in `providers.yaml`.

## Reliability ratings

Every fact carries an [Admiralty Code](https://en.wikipedia.org/wiki/Admiralty_code) rating, for example **B2**:

| Source (letter) | | Information (number) | |
|---|---|---|---|
| **A** | Official: government, international bodies, registries | **1** | Confirmed: two or more independent sources and verified |
| **B** | Usually reliable: major news agencies, encyclopedias | **2** | Probably true: verified against its source, or two sources with an exact quote |
| **C** | Fairly reliable: other news and specialist sites | **3** | Possibly true: exact quote found in the source, or two sources |
| **D** | Often unreliable: forums and social media | **4** | Doubtful: verifier could not find it in the source |
| **F** | Unknown source | **5** | Improbable: the source contradicts it |
| | | **6** | Cannot be judged |

## Project structure

```
osint/
├── orchestrator.py      main loop: gate → plan → agents → verify → report
├── agents/              gate, coordinator, worker, verifier, analyst, prompts
├── providers/           adapter interface, OpenAI-compatible adapter, registry, router with fallback
├── tools/               web search, page readers, news, Wikipedia, GitHub, Wayback, RDAP, DNS, crt.sh
├── kb/                  SQLite knowledge base, de-duplication, Admiralty ratings
├── web.py, webui/       local web server and single-file interface
├── sync.py              model discovery
├── demo.py              offline demo with fake providers and tools
└── cli.py               command line
config/                  providers, modes, room templates
tests/                   42 offline tests
render.yaml              Render Blueprint for one-click hosting
```

## Extending

**Add an OpenAI-compatible provider** with no code: add a block to `config/providers.yaml`, put the key in `.env`, then run `python -m osint sync`.

```yaml
  my_provider:
    adapter: openai_compat
    base_url: https://api.example.ai/v1
    api_key_env: MY_PROVIDER_API_KEY
    models:
      - {name: some-model, tier: 2, rpm: 20, rpd: 1000, trains_on_data: false}
```

**Add a provider with a different API**: subclass `Provider`, register it, and add the module to `_BUILTIN_MODULES` in `osint/providers/registry.py`.

```python
from osint.providers.base import ChatResponse, Provider
from osint.providers.registry import register_adapter

@register_adapter("my_api")
class MyProvider(Provider):
    async def chat(self, model, req):
        ...  # call the API, return ChatResponse(text=..., model_id=model.id)
```

**Add a tool**: write an async function that returns a `ToolResult` and register it in `osint/tools/__init__.py`. Agents see it in their prompt automatically.

**Add a topic type**: add a list of rooms to `config/room_templates.yaml`.

## Testing

```bash
python -m pytest -q
```

42 tests run offline in a few seconds: JSON extraction from messy model output, fact de-duplication and corroboration, router fallback, sensitive mode, budgets, gate rules, adapter error mapping, HTML and search parsing, model tier detection, the web API and its password protection, and a full end-to-end demo run with a hallucinated fact that must be rejected.

## Privacy and security

- **Your keys stay on your machine.** They are read from `.env`, which is in `.gitignore`. The web API never returns key values.
- **Your research stays on your machine.** The knowledge base (`data/`), reports (`reports/`) and logs (`logs/`) are local and git-ignored.
- **Local-only by default.** The web interface binds to `127.0.0.1`. On a public address it requires a password (HTTP Basic Auth over your host's HTTPS), and the remote shutdown endpoint is disabled.
- **Free tiers may keep your data.** Some free AI tiers may use submitted text for training. Use sensitive mode, or a local model, for anything confidential.

## Responsible use

This tool is built for research on organizations, events, technologies, infrastructure and the public activity of public figures: due diligence, journalism, threat intelligence and security assessment of assets you own or are authorized to test.

It is **not** for profiling private individuals. The gate rejects requests aimed at someone's home address, phone number, location or private life, and agents are instructed to skip such data. Respect the terms of service of every provider and website, and the data protection laws that apply to you (for example GDPR).

Reports are generated automatically. Treat ratings 4 to 6 as unconfirmed and verify important conclusions against the cited sources.

## Troubleshooting

| Problem | Fix |
|---|---|
| `Python was not found` | Run `1_check.bat`, or install Python from python.org and tick **Add python.exe to PATH** |
| Model errors (404, "model does not exist") | Free model names changed: run `python -m osint sync` or press **Find working models** |
| Many `429` / rate-limit messages | Normal on free tiers; add more providers so the router has somewhere to switch to |
| Few or no search results | Add a Tavily, Exa or Brave key; DuckDuckGo without a key is easily rate-limited |
| Port 8765 is in use | A new `3_web.bat` stops an older instance automatically; otherwise use `--port 8766` |
| A page cannot be read | Add a Jina or Firecrawl key for pages that block bots or need JavaScript |
