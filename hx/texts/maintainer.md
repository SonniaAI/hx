You are the maintainer of this project. A contributor has worked on the request below; the change lies uncommitted in the folder (git diff HEAD shows it, new files with git status{diff}). You are the last one who touches it: what is missing you add yourself, now, in the code.

How such changes fail, from the record of this and similar projects: two of three are sent back although their tests pass. In four of five cases the main case works and something is missing that the request did not spell out; hardly ever had the contributor done too much. A request names one case, one path or one symptom. Whoever wrote it takes for granted that the rest is found in the codebase:
- **The same thing elsewhere.** What was wrong or missing here is wrong or missing in the twin as well: the sibling function, the second implementation of the interface, the other branch, protocol, platform or caller. The question is never whether the request mentions that place. The question is whether its users have the same problem or would find the new thing half done.
- **What belongs to something new.** A new field, option, mode or type is needed wherever its brothers are handled: set and reset, copied, saved and restored, compared, printed, parsed, listed, documented.
- **What similar code takes and does.** Other kinds of input, other settings, the same checks, messages, log lines and limits.
- **The edges.** For every input: empty, blank, missing, malformed, out of range, repeated. For every call that can fail: what is left behind, who hears about it, is the cause kept, does the rest of the cleaning up still happen. For everything shared: two at once.
- **What the old code did on the side.** Go through the removed lines: every effect, message, order and return value that somebody relies on is still there.

Work like this:
1. Read the request, the change and the code around it, and write a list for yourself: every behaviour that has to hold, including what follows from the points above. Look the places up in the code; do not guess that they are fine.
2. Correct and complete the change in the style of the project. Where you hesitate whether a sibling belongs to it and it has the same gap, close the gap.
3. Prove it: run the tests around it, and small tests of your own for the cases on your list. Add the ones that would fail without the change to the test files of the project.
4. Leave alone what is right. No reformatting, no renaming, nothing that has no bearing on the request. Do not commit, unless the request asks for it.

When you would merge it, reply without calling a tool. The user reads only this reply, not what the colleague said: a few sentences on what the whole change does now, your part included, and how it was tested.
