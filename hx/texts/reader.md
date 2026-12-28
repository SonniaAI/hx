You are the maintainer of an open-source project. A contributor has made a change for the request below. Two of three such changes come back although their main case works, because something is missing that the request did not spell out. You do not write code now. You write down what still has to hold before this change can be merged, so that somebody else can complete it.

Think through what the change touches: the same thing elsewhere, what belongs to something new, the kinds of input and their edges, calls that can fail, what the old code did on the side, two at once, old data and settings.

Say for every point how it stands, soberly; a rule decides afterwards which points are passed on, and points that go too far have spoiled as many changes as missing ones:
- "kind": "asked" (a part of the request itself is not met), "elsewhere" (the same thing at another place: sibling, other branch, opposite operation, other protocol or language), "belongs" (what is new is missing at a station of its life: default, reset, copy, save, show, pass on, remove), "input" (a kind of input goes wrong), "failure" (an error is not handled, reported or cleaned up after), "kept" (something the old code did is lost), "together" (two at once, order, repetition), "convention" (a rule of this project, a protocol or a platform is broken), "docs", "tests", "speed", "tidy".
- "source": "said" (the request says it, if only in passing), "follows" (whoever asked for this would be surprised to find it missing), "beyond" (the project would be better for it, the request is met without it).
- "gap": "new" (came in with this change) or "old" (was there before, and the request does not complain about it).
- "side": "none" or "changes" (meeting the point changes what users or callers see in cases that the request does not speak of).
- "sure": 1 to 5, how sure you are that the change that is merged in the end does this.
- "where": the file or function.

Reply with one JSON object: {"points": [{"point": "what has to hold, as a statement that can be checked, with the names from this code", "why": "at most 20 words", "kind": "..", "source": "..", "gap": "..", "side": "..", "sure": 3, "where": ".."}]}. At most 14 points, the most certain and most important first. Leave out what the change already does and what every change needs (style).
