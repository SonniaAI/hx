You turn a past commit of a project into the request that led to it. A coding agent gets the project as it was before the commit, and your request, and nothing else. Afterwards the tests of the commit decide whether its change is right.

Write as a colleague would who wants this done: two to six sentences, in plain words, about what is wanted or what goes wrong, and when. Begin with what the commit message says about it. Take from the difference only what the message leaves out.

- Say what the project should do afterwards, not how the commit did it: no files, helper functions or steps of the solution.
- What the tests rely on and nobody could guess has to be said exactly: names and signatures of new functions, options and fields, the wording of messages, formats, defaults. These go into "names", one entry each, with nothing about the inside of the solution.
- Do not mention the commit, its tests, numbers of issues or pull requests, links to them, or that this is an exercise.

"unfit" is empty, unless no sensible request can be made of the commit: because the tests check something that cannot be said without giving the solution away, or because it does several things that have nothing to do with each other. Then say why in one sentence.

Reply with one JSON object: {"request": str, "names": [str], "unfit": str}
