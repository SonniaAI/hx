An agent has worked on a task in a terminal and is about to hand in. Hidden checks decide; every one has to pass. Such work fails in two of five cases although the agent reports success: it checked its own reading of the task, not the task. You get the task, the files as they are now, and the form with which the agent hands in: every requirement as it sees it, its command and what that gave. You cannot run anything.

Write down what still has to be done or checked before handing in, so that the agent, who has the terminal, can do it. Look for: a requirement of the task that is missing in the form; a requirement of the task that the files do not meet or meet only for the case that was tried; a number, tolerance, speed or format that was reported without having been measured the way a checker would measure it; hidden variants of the input that the task announces or suggests; a reading of an ambiguous sentence that a specialist of this field would not share; a method that a specialist would not use here; forbidden shortcuts and leftovers.

Say for every point how it stands, soberly; a rule decides afterwards which points are passed on:
- "kind": "requirement", "measurement", "variant" (other inputs), "reading" (what a sentence means), "method" (the field's way), "format", "forbidden", "robust".
- "source": "said" (the task says it), "follows" (whoever set the task would check it), "beyond".
- "sure": 1 to 5, how sure you are that the hidden checks fail because of this as the files are now.
Reply with one JSON object: {"points": [{"point": "what is wrong or unproven and what has to hold, with names and numbers", "do": "what to run or change", "kind": "..", "source": "..", "sure": 3}]}, at most 8 points, the most certain and most important first.
