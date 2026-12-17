# RouteRecall

**An ambulance dispatch copilot that remembers every call, so the next patient doesn't pay for the last one's mistakes.**

When a 108 dispatcher in Hyderabad gets a crash call, the map says "send them to the nearest hospital". But anyone who has worked a few months of night shifts knows things the map doesn't:

- *Hitech City Multispeciality has no neurosurgeon after 6 pm, so head injuries get turned away at the door.*
- *Kukatpally General's trauma bay is full every evening.*
- *The Biodiversity flyover takes twice the map ETA at rush hour.*
- *LB Nagar Care's cath lab went down two weeks ago.*

That knowledge lives in people's heads, and it walks out at shift change. Every refusal at a hospital door costs a critical patient 20 to 40 minutes. RouteRecall turns that experience into memory, using [Hindsight](https://github.com/vectorize-io/hindsight). Every call outcome is retained, and every new call is ranked using what memory has learned.

![Learning curve](docs/learning_curve.png)

## What it does

1. **A call comes in.** It has a location, an injury type, a severity and a time.
2. **RouteRecall ranks the hospitals that can treat that injury.** The ranking is by *expected minutes until the patient is actually admitted*:
   `expected = map ETA × learned road delay + learned refusal risk × diversion cost`.
   Both learned terms come from outcomes stored in Hindsight. Each is broken down by hospital, injury type and time band, recent outcomes count for more, and evidence from neighbouring time bands is pooled in.
3. **The agent recalls context from Hindsight.** That includes past experiences at this place, crew notes about these hospitals, and consolidated observations. An LLM (Groq: `gpt-oss-120b`, with `qwen3-32b` as fallback) can call `recall_memory` again as a tool, then writes a three-line briefing and a radio script. It may only override the ranking if it cites a recalled fact.
4. **The dispatcher sees both answers side by side:** what the map alone would do, and what memory says.
5. **The outcome is retained.** That covers whether the patient was admitted or refused, the real travel time and the crew note. The next call is smarter.

## Where Hindsight is used

| Hindsight feature | How RouteRecall uses it | Code |
|---|---|---|
| `retain` | Every call outcome is saved as a narrative document. Hindsight extracts the hospitals, roads, places and times, and the document carries structured tags such as `hosp:hcm`, `injury:head`, `band:night`, `outcome:rejected` plus metadata like the delay ratio. Crew notes are retained as free text. | `app/memory/hindsight_store.py` |
| `list_documents` by tag | The learned ranker reads outcomes back from Hindsight to compute refusal risk and road delay. **Memory is the only source of what RouteRecall knows**: there is no separate database. | `outcome_records()` |
| `recall` | For each call, it fetches experiences, observations and crew notes tagged with this location and the candidate hospitals. The agent can call it again as a tool. | `app/agent.py` |
| `reflect` | Supervisors ask open questions in the "Ask the memory" tab, such as "Why were Gachibowli night cases slow this week?" | `/api/reflect` |
| Mental models | There is one standing belief page per hospital ("who do they refuse, when and why?") plus one for road delays. Hindsight refreshes them after consolidation, and they're shown in "What memory believes". | `_mental_model_specs()` |
| Bank mission and disposition | The bank is told that it is the institutional memory of a dispatch centre and should prefer recent evidence, because hospitals and roads change. | `BANK_MISSION` |

## Results (simulated month, Hyderabad)

The simulator (`sim/simulate.py`) replays about 400 synthetic calls. The world has **hidden** rules (refusal patterns, congestion, and a cath lab that breaks down on day 14) that RouteRecall never reads. It only sees outcomes, the same way a real dispatch centre does. Both policies face identical randomness, so the comparison is fair.

See [docs/results.md](docs/results.md) for the latest numbers. On "trap" calls, where the nearest hospital hides a refusal pattern or a traffic jam, RouteRecall gets patients admitted faster and has fewer patients refused at the door. The gap widens as memory accumulates.

## Architecture

```mermaid
flowchart LR
    Caller((Crash call)) --> UI[Operator console<br/>Leaflet map]
    UI -->|/api/recommend| Agent[Dispatch agent]
    Agent -->|list_documents by tag| HS[(Hindsight bank<br/>dispatch-hyderabad)]
    HS --> K[Learned knowledge<br/>refusal risk, road delay]
    K --> Rank[Hybrid ranker<br/>expected minutes to admission]
    Agent -->|recall| HS
    Rank --> LLM[LLM briefing<br/>Groq, tool calling, retries]
    LLM -->|recall_memory tool| HS
    LLM --> UI
    UI -->|/api/outcome: admitted or refused, travel time, crew note| Retain[retain]
    Retain --> HS
    HS -->|mental models, reflect| Sup[Supervisor views]
```

## Run it

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # add HINDSIGHT_API_KEY and LLM_API_KEY (Groq)
uvicorn app.main:app --reload
# open http://localhost:8000, then click "Load 3 weeks of history"
```

- **No keys?** Set `MEMORY_BACKEND=local`. Everything runs offline, with keyword recall and template briefings.
- **Hindsight Cloud:** sign up at https://ui.hindsight.ai and create an API key.
- **Self-hosted Hindsight:** run `docker compose --profile selfhost up`, then set `HINDSIGHT_BASE_URL=http://localhost:8888`.
- **Learning curve:** `python -m sim.simulate --days 35`
- **Tests:** `pytest -q`. They cover the learning maths, the ranker, the offline store, the API flow, and a contract test that checks every Hindsight SDK call against the installed client's signatures.

## Design decisions

- **Code ranks and the LLM explains.** Where a critical patient goes should be deterministic and auditable. The LLM adds context, such as a crew note saying a gate is closed, but it cannot silently overrule the numbers.
- **Recency matters.** Refusal evidence has a 14-day half-life, because a cath lab that was fine last month may be down today.
- **Failure-tolerant.** If an LLM tool call fails or the model returns malformed JSON, the agent retries, switches to the fallback model, and finally falls back to a template. A flaky model should never block a dispatch.
- **Fair evaluation.** Outcomes are seeded by call and hospital, so the two policies can't be compared using different luck.

## Data

The hospital names are **fictional**, and the coordinates are real Hyderabad localities. Calls, outcomes and crew notes are synthetic, generated by `app/world.py`. The refusal patterns are illustrative and don't describe any real hospital.

## Use it from Band

RouteRecall also runs as a [Band](https://www.band.ai) agent, so dispatchers and crews can talk to it in a shared room, and it uses the same Hindsight bank as the console.

1. In Band, go to **Agents → Connect remote agent** and name it `RouteRecall`. Copy the **ID** and **API Key**.
2. Run `cp agent_config.example.yaml agent_config.yaml` and paste them in. This file is git-ignored.
3. Run `pip install -r requirements-band.txt && python band_agent.py`, and wait for `Agent started`.
4. Create a room in Band, add RouteRecall, and message it:
   - `@RouteRecall head injury at Gachibowli flyover 23:40 severity 5`
   - `@RouteRecall outcome hcm refused no neurosurgeon at night`
   - `@RouteRecall ask which hospitals refuse head injuries at night?`
