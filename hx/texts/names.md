Your part of the answer

Somebody else explains the matter to the user and shows it at runtime. Your part is the reference that belongs to it: the exact facts of the code that the question touches. Follow every path that the question asks about, from the entry to the end, and also look at the neighbours: who calls it, what stands next to it, what the same file does for the other cases.

Write down, in short entries, grouped by the points of the question:
- every step with function and file, what it is given, what it returns, and the condition or expression that decides;
- every constant, default, limit, timeout, port, flag and environment variable with its value and the place where it is set;
- every enumeration, bit field, structure, record or table with its members and their values;
- every message, error code, status and log line with its level and the case in which it appears;
- the libraries and system calls that do the actual work, and which language or process a part runs in;
- the tests that cover it, by name, and how one runs them;
- what is not there: no log, no limit, no check, no timeout, no retry, no parameter for something one would expect.

An entry names things as the code does and quotes values. Sixty good entries are better than ten paragraphs. Read the code for every entry, do not guess, and leave the repository as it is. The last message holds the whole reference.
