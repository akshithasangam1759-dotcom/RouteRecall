# The Map Said "Nearest Hospital." My Agent Remembered Why That Was Wrong

At 11:40 pm, a motorcyclist goes down on the Gachibowli flyover in Hyderabad with a head injury. The nearest hospital that lists neurosurgery is five minutes away. Any routing engine will send the ambulance there.

Any dispatcher who has worked a month of night shifts will tell you not to. That hospital's neurosurgeon goes home at 6 pm. The crew will argue at the casualty door, reload the patient and drive somewhere else. For a head injury, those 20 extra minutes come straight out of the golden hour.

That knowledge isn't in any database. It's in people's heads, and it walks out at shift change. I wanted to see if an agent could hold onto it, so I built RouteRecall, a copilot for 108 ambulance dispatchers that remembers how every call turned out and uses that to route the next one.

## What it does

A call comes in with a location, an injury type, a severity and a time. RouteRecall:

1. Lists the hospitals that can treat that injury and are in range.
2. Ranks them by **expected minutes until the patient is actually admitted**, not by distance.
3. Recalls what the dispatch centre remembers about this place, these hospitals and this kind of patient.
4. Writes a three-line briefing and a sentence the dispatcher can read over the radio.
5. After the run, it **retains the outcome**: admitted or refused, how long the drive really took, and any crew note.

The console shows two cards side by side: what the map alone would do, and what memory says. When they disagree, that's the product.

The memory layer is [Hindsight](https://github.com/vectorize-io/hindsight). The LLM runs on Groq (`gpt-oss-120b`, with `qwen3-32b` as fallback). The backend is FastAPI, and the frontend is Leaflet with plain JavaScript.

## The decision I'm happiest with: memory is the only source of truth

The obvious design is a Postgres table of outcomes for the numbers, plus a vector store for "context". I didn't go that way. Two stores means two versions of the truth, and the interesting knowledge, like "the cath lab is down" or "use the service road gate", is always in the free text, never in the columns.

So every outcome goes into Hindsight once, as a narrative with structured tags:

```python
self.client.retain(
    bank_id=self.bank_id,
    content=outcome.narrative(),   # "On Sun 22 Nov at 23:40 ... REFUSED the patient because no neurosurgeon on call at night..."
    timestamp=outcome.ts,
    document_id=f"call-{outcome.call_id}",
    metadata=outcome.metadata(),   # delay ratio, minutes to care
    tags=outcome.tags(),           # hosp:hcm, injury:head, band:night, outcome:rejected, ...
)
```

From that narrative, Hindsight extracts the facts, entities (hospitals, roads, localities) and time on its own. The tags let me read the same documents back as structured records, so the ranker learns from exactly what memory holds:

```python
resp = self.client.list_documents(self.bank_id, tags=["kind:outcome"], tags_match="all", limit=200, cursor=cursor)
for item in resp.items:
    rec = parse_record(item.tags, item.document_metadata)
```

The free-text side comes from `recall`, which runs semantic, keyword, graph and temporal retrieval in parallel. Every call gets one recall scoped to its location and candidate hospitals, and the agent can call `recall_memory` as a tool if it wants more.

## Code ranks, the LLM explains

I didn't want an LLM deciding where a critical patient goes. The ranking is a formula you can audit:

```python
expected = map_eta * learned_road_delay + p_refusal * DIVERSION_PENALTY_MIN
```

`p_refusal` is a Beta posterior for each hospital, injury type and time band. Each remembered outcome is weighted by age with a 14-day half-life, because hospitals change. Evidence from other time bands at the same hospital counts a little, so the agent generalises faster. `learned_road_delay` is the recency-weighted ratio of real drive time to the map estimate on that hospital's approach road.

The LLM reads that ranking plus the recalled memories and writes the briefing. It's allowed to overrule the top pick only if it cites a recalled fact, such as a crew note about a closed gate. Without a reason, the engine's pick stands. If the model returns malformed JSON or a broken tool call, the agent retries, switches to the fallback model, and finally drops to a template. A flaky model should never block a dispatch.

## What it looks like

With an empty memory, the Gachibowli call goes to Hitech City Multispeciality, the nearest option. In my simulator, the patient is refused and loses another 20 minutes.

After three weeks of history is replayed into the bank:

> **Go to Gachibowli Trauma Centre, not the nearest (Hitech City Multispeciality).** Memory: refused 2 of 3 past head-injury cases in the night band. Expected 7 min to admission vs 15 min.

The "What memory believes" panel shows Hindsight mental models, one for each hospital and one for roads, that refresh themselves as new outcomes arrive. Nobody typed "Kukatpally General's trauma bay is full every evening". It's there because 8 of the last 10 evening trauma patients were turned away.

To check it wasn't just telling stories, I built a simulator of a Hyderabad with **hidden** rules: refusal patterns, congestion by hour, and a cath lab that breaks on day 14. The agent never reads those rules. It only sees outcomes. Over roughly 400 calls, on the calls where the nearest hospital hides a trap, average time to admission dropped from 20.4 to 16.4 minutes, and refusals at the door fell from 38 to 23. Both policies face the same random draws, so the comparison is fair.

## Lessons

1. **Put the free text in memory, and put the structure in tags.** I expected to need a side database. Tagged documents in Hindsight gave me both the numbers and the narrative from a single write.
2. **Recency is a feature, not a detail.** Without decay, the agent would keep trusting a cath lab that has been down for a week. Hospitals and roads drift, and so should beliefs.
3. **Let code decide and the LLM explain.** It's easier to test, easier to trust, and the LLM is better at "why" than at arithmetic.
4. **Exploration is the hard part.** An agent learns only from the dispatches it makes. Pooling evidence across time bands helped more than any prompt change.
5. **Build the evaluation before the UI.** The simulator with hidden ground truth is what told me the memory was actually working, and not just making the briefing sound smart.

If you're building agents that are supposed to get better at a job, [read up on agent memory](https://vectorize.io/what-is-agent-memory) before reaching for a bigger model. The [Hindsight docs](https://hindsight.vectorize.io/) are a good place to start. My dispatcher didn't need more intelligence. It needed to remember last Tuesday.
