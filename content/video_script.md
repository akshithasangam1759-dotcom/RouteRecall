# Demo video script (about 3 minutes)

Record at 1080p. Use browser zoom at 110% and close notifications. Before recording, start the app, click **Load 3 weeks of history**, and wait until the header shows about 180 outcomes.

## 0:00–0:30 Intro (talking head, or voice over the console)
> "Hi, I'm ___ and this is RouteRecall. It's a copilot for 108 ambulance dispatchers in Hyderabad. The problem: the map always says 'go to the nearest hospital'. But dispatchers who've done a few months of night shifts know which hospitals turn patients away, and when. That knowledge leaves at shift change. Every refusal at the door costs a critical patient 20 to 40 minutes."

## 0:30–1:00 The problem: no memory
*Click* **Wipe memory**, *then the* **Night head injury near Gachibowli** *call.*
> "With an empty memory, RouteRecall behaves like the map: Hitech City Multispeciality, 5 minutes away. Both cards agree."

*Click* **Dispatch to nearest**. *If it shows* "✗ Refused at the door", *point at it.*
> "The patient gets refused: there's no neurosurgeon at night. They lose 20 more minutes. And that outcome is now retained into Hindsight."

## 1:00–2:30 Live demo: memory on
*Click* **Load 3 weeks of history**. *Show the header counter going up.*
> "Here's three weeks of the dispatch centre's history replayed into a Hindsight memory bank. Every call outcome is a retained document: which hospital, which injury, what time, admitted or refused, and how long the drive took."

*Click the Gachibowli call again.*
> "Same call. Now the two cards disagree. The map still says Hitech City. RouteRecall says Gachibowli Trauma Centre, because memory shows Hitech City refused most night head injuries. Expected time to admission is 7 minutes instead of 15."

*Point at the ranking table, then at* **Recalled from memory**.
> "The ranking is plain maths on learned numbers: ETA times the learned road delay, plus refusal risk times the cost of a diversion. Code makes the decision, so it's auditable. The LLM only writes the briefing, from what Hindsight recalled. Here's a crew note from two days ago saying exactly why."

*Click* **Evening head injury at Jubilee Hills**.
> "Jubilee Hills, evening. It learned that the neurosurgeon leaves at 6 pm, and it routes to Mehdipatnam instead."

*Open the* **What memory believes** *tab.*
> "These are Hindsight mental models: standing beliefs per hospital and per road, which refresh themselves as new outcomes arrive. Nobody wrote these rules."

*Open* **Ask the memory**, *type* "Which hospitals should we avoid for head injuries at night, and why?"
> "Supervisors can ask questions too. That's Hindsight's reflect working over every call."

## 2:30–3:00 Wrap-up
*Open the* **Learning curve** *tab.*
> "We replayed a month of calls against a world with hidden rules the agent never sees. With memory, patients on the tricky calls get admitted faster, and fewer are turned away. The thing that surprised me: the agent didn't need a smarter model. It needed to remember. RouteRecall is on GitHub. Thanks for watching."

## YouTube title options
1. I Gave an Ambulance Dispatcher a Memory. It Stopped Losing Patients at the Door
2. The Map Says Nearest Hospital. The Memory Says Otherwise
3. Building an AI Dispatcher That Learns Which Hospitals Refuse Patients
4. Why My Ambulance Agent Needed Memory, Not a Bigger Model
5. Agent Memory in Practice: Rerouting Ambulances With Hindsight

## Thumbnail prompt (for Nano Banana, 16:9)
"A dark map of Hyderabad at night with a red ambulance route that swerves away from one hospital marked with a red X toward another glowing hospital. Bold white text: 'THE MAP WAS WRONG'. The presenter's face on the right looking surprised. High contrast, YouTube thumbnail style, 16:9."
