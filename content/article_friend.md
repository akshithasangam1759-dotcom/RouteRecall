# How I Proved My Ambulance Agent Was Learning, Not Just Talking

The easiest thing in the world is to build an agent that sounds like it learned something. Add a memory layer, recall a few past conversations, and the LLM produces a fluent paragraph that cites them. The demo looks great. Whether the decisions actually got better is a separate question, and usually nobody answers it.

We built RouteRecall, a copilot for 108 ambulance dispatchers in Hyderabad. It remembers how past calls turned out (which hospitals refused which patients, at what hours, and which roads choke at rush hour) and uses that to route the next ambulance. My part was answering the boring question: **does memory make the routing better, and by how much?**

## A city with secrets

You can't evaluate learning on data where you don't know the right answer. So I built a synthetic Hyderabad with hidden ground truth:

```python
_REFUSALS = [
    ("hcm", "head",   "night",   0.85, "no neurosurgeon on call at night"),
    ("kgh", "trauma", "evening", 0.75, "trauma bay full during the evening rush"),
    ("mgc", "trauma", None,      0.6,  "it is mainly a cardiac centre and lacks trauma beds"),
    ...
]
_CONGESTION = {"Biodiversity flyover": {"morning": 1.7, "evening": 2.3}, ...}
```

And one rule that changes partway through the month: LB Nagar Care's cath lab breaks on day 14, after which cardiac patients are refused 90% of the time.

The agent never imports this module. It only ever sees outcomes: "admitted", or "refused because…", plus the real drive time and sometimes a crew note. That's exactly what a real dispatch centre gets.

## Memory is the only channel

Every outcome is retained into a [Hindsight](https://github.com/vectorize-io/hindsight) memory bank as a narrative with tags (`hosp:hcm`, `injury:head`, `band:night`, `outcome:rejected`). The ranker rebuilds its knowledge by reading those documents back from Hindsight. There's no side table it could cheat from. If memory doesn't hold it, the agent doesn't know it.

```python
k = Knowledge(memory.outcome_records(), call.ts)   # read back from memory, nothing from the future
mem_choice = rank(call, k)[0].hospital_id
base_choice = rank(call, None)[0].hospital_id      # map-only: nearest capable hospital
```

## A fair fight

The first version of my evaluation was unfair in a subtle way. Each policy drew its own random numbers, so one could just get luckier with traffic. The fix was to seed every outcome by the pair of call and hospital:

```python
rng = random.Random(zlib.crc32(f"{call.id}|{hospital_id}".encode()))
```

If both policies send the patient to the same hospital, they get the identical outcome. Any difference comes only from a different decision.

The second trap was averaging over everything. Most calls are boring: the nearest hospital is fine, and memory correctly agrees with the map. Averaging those in hides the effect. So I also report **trap calls**, where the map's choice hides a refusal pattern or a jam, which is exactly where experience should matter.

## Results

Over a simulated month (about 400 calls):

| | Map only | RouteRecall |
|---|---|---|
| Avg minutes to admission, trap calls | 20.4 | **16.4** |
| Avg minutes to admission, all calls | 15.8 | **14.0** |
| Patients refused at the door | 38 | **23** |

The learning curve is the part I like. In week one the two policies are nearly identical, because there's nothing to remember yet. By week three the gap opens, and it holds after the cath-lab change, because evidence decays with a 14-day half-life and recent refusals outweigh old acceptances.

## What it still gets wrong

It's not magic, and the misses are instructive:

- **It only learns from its own choices.** If it stops sending patients somewhere, it stops learning about that hospital. Pooling evidence across time bands helps, but a real deployment would want some deliberate exploration on low-severity calls.
- **Close calls stay close.** At KPHB in the evening, the nearest hospital refuses often, but the alternative is far away. RouteRecall keeps the nearest hospital and tells the dispatcher to pre-alert. That's the right call, but it's a less dramatic demo.
- **Structured stats lag behind sudden changes.** When the cath lab broke, the crew note ("cath lab under repair") was in memory before the refusal count caught up. That's where Hindsight's `recall` over free text earns its place: the LLM briefing can surface that note while the numbers are still catching up.

## Takeaways

1. **Hide the ground truth from the agent, and keep it for yourself.** That's the only way to know whether learning happened.
2. **Use common random numbers** when comparing policies, or you're measuring luck.
3. **Report the slice where memory should matter,** not just the overall average.
4. **Make memory the only channel.** If your agent can read state that isn't in memory, your evaluation is measuring something else.

If you're building agents that are meant to improve on the job, it's worth reading [how agent memory differs from RAG](https://vectorize.io/what-is-agent-memory) and going through the [Hindsight documentation](https://hindsight.vectorize.io/). Then build the simulator before the demo.
