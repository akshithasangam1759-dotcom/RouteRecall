# LinkedIn posts (one per person; keep event names out of the text)
Put the article link in the first comment and the GitHub repo link in the post. Then add a second comment: "Here's a link to Hindsight if you want to check it out: https://github.com/vectorize-io/hindsight". Tag Code.in.

---
## Thaneesh

The map says "nearest hospital". Dispatchers who've worked nights know it's often wrong.

I built RouteRecall: a copilot for 108 ambulance dispatchers that remembers how every call ended.

What changed once it had memory:
→ Before: a night head injury at Gachibowli goes to the nearest hospital, which refuses it. +20 min.
→ After: it routes to a trauma centre 2 minutes further away, because memory shows the nearest one refused most night head injuries.

What I'd copy tomorrow:
• Code ranks, the LLM explains. Never let the model do the arithmetic.
• Use recency decay on beliefs. Hospitals and roads change.
• One store. Hindsight agent memory holds both the narrative and the tags.

Repo: https://github.com/akshithasangam1759-dotcom/routerecall

#AIAgents #AgentMemory #Hindsight #LLM

---
## Teammate

Most "agents with memory" demos prove the agent can quote its memory, not that it decides better.

We tested ours properly. RouteRecall routes ambulances in a simulated Hyderabad with hidden rules it never sees: which hospitals refuse whom, and which roads jam when.

How we kept it honest:
• Hide the ground truth from the agent.
• Give both policies the same random numbers.
• Report the "trap" calls, not just averages.

Result over about 400 calls: 20.4 → 16.4 min to admission on trap calls, and 38 → 23 refusals at the door.

Hindsight agent memory is the only channel the agent learns through, so the curve is real.

Repo: https://github.com/akshithasangam1759-dotcom/routerecall

#AIAgents #AIMemory #Hindsight #LLM
