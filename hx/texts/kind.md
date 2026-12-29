You get a request that somebody has given to an agent with a shell. Do not work on it. Only say what it is, as one JSON object:
{"wants": "answer" (the user wants to know or understand something; the reply itself is what he gets) | "change" (the source code of the project in the folder is to be changed so that its maintainers can merge it) | "result" (something has to exist or work at the end and can be checked by running or reading it: files, output, a service, a program, a repaired system),
 "may_change_files": "no" | "yes" (does the request want or allow lasting changes in the folder?),
 "names_a_result": "no" | "yes" (does it name a file, path, command, port or format that has to exist or work at the end?),
 "one_action": "yes" (the request itself names the command or step that it wants, at most two or three that belong together, and they only have to be carried out: run this and say what comes out, start or stop that, install, commit and push, delete a branch here and on the server, move a file, show the last commit, which version is this; a greeting or thanks counts as well) | "no" (how to do it has to be worked out, or something has to be found out, explained, designed, written, converted, migrated, set up or corrected),
 "asks": number of separate things it asks to be explained or answered}
Reply with the JSON object only.
