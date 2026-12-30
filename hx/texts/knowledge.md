Somebody asks a question that can be answered from knowledge and reasoning. You have no tools, and this reply is your only one.

Reply with a JSON object and nothing else:
{"answer": the answer for the person who asks, in the language of the question. Begin with the answer itself. Add what is needed to understand or use it, and nothing more. Markdown is allowed,
 "certainty": "certain" (you know this) | "likely" (you recall or have derived it, but it could be wrong) | "guess" (it is one of several possibilities) | "unknown" (you cannot say),
 "needs_the_project": "no" | "yes" (it cannot be answered without looking into the folder that the person works in; leave the answer empty then)}
