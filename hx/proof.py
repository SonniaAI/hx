"""The report of a trial: what came out, how far it can be trusted, and what it does not show. As Markdown and as one page of HTML that needs nothing else."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from html import escape
import math
from typing import Any

Row = dict[str, Any]  # commit, day, subject, request, results: {arm: what trial.py has written into result.json, and "verdict": what the examiner has found}
CHANCE = 0.05


@dataclass
class About:
    """what the report has to say besides the results"""

    project: str
    day: str
    titles: dict[str, str]  # arm -> how it is called
    test: str
    minutes: float  # the time limit of a run
    looked_at: int
    unfit: dict[str, int]  # why commits could not be examined -> how many
    public: str  # where everybody can read the project, or nothing
    spent: float
    unknown: bool = False  # the price of something was not known
    examiner: str = ""  # who has said whether a change is complete, or nothing if only the tests count
    helped: bool = False  # the examiner is also the reviewer of HX
    worked: list[str] = field(default_factory=list)  # the arms whose own model is the examiner
    examined: float | None = 0.0  # dollars for the examiner, None if its price is not known. They are in `spent` as well


def wilson(good: int, n: int) -> tuple[float, float]:
    """the range that holds the true share with 95% certainty"""
    if not n:
        return 0.0, 1.0
    z, p = 1.959964, good / n
    middle, width = p + z * z / (2 * n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, (middle - width) / (1 + z * z / n)), min(1.0, (middle + width) / (1 + z * z / n))


def by_chance(a: int, b: int) -> float:
    """How often two equally good arms would differ at least this clearly, if a changes are right only with the one and b only with the other (sign test)"""
    n = a + b
    return min(1.0, 2 * sum(math.comb(n, k) for k in range(max(a, b), n + 1)) / 2 ** n) if n else 1.0


def judged(rows: list[Row], arm: str) -> list[dict[str, Any]]:
    return [r["results"][arm] for r in rows if arm in r["results"] and r["results"][arm]["status"] in ("passed", "failed")]


def mean(values: list[float | None]) -> float | None:
    return None if not values or None in values else sum(values) / len(values)  # type: ignore[arg-type]


def money(x: float | None) -> str:
    return "not known" if x is None else f"${x:.2f}"


def called(title: str) -> str:
    """the name of an arm without its models, in the middle of a sentence"""
    name = title.partition(" (")[0]
    return name[0].lower() + name[1:] if name.startswith("The ") else name


def many(n: int, thing: str) -> str:
    return f"{n} {thing}{'' if n == 1 else 's'}"


def points(r: dict[str, Any] | None) -> list[tuple[str, dict[str, Any]]]:
    """(must-have, its verdict) for a result that was examined"""
    got = (r or {}).get("verdict") or {}
    return list(zip(got.get("points") or [], got.get("verdicts") or []))


def passed(r: dict[str, Any]) -> bool:
    return r["status"] == "passed"


def complete(r: dict[str, Any]) -> bool:
    """could it be merged?"""
    return passed(r) and all(v["met"] for _, v in points(r))


def share(good: int, n: int) -> list[str]:
    low, high = wilson(good, n)
    return [f"{good} of {n}", f"{low:.0%} and {high:.0%}" if n else ""]


def table(about: About, rows: list[Row]) -> tuple[list[str], list[list[str]]]:
    between, x = "The true share lies between", bool(about.examiner)
    head = ["", *(["Could be merged", between] if x else []), "Tests passed", between, *(["Must-haves met"] if x else []), "Dollars a change", "Minutes a change", "Broken down"]
    out = []
    for arm, title in about.titles.items():
        done = judged(rows, arm)
        seen = [r for r in done if points(r)]
        met = mean([sum(v["met"] for _, v in points(r)) / len(points(r)) for r in seen])
        minutes = mean([r["minutes"] for r in done])
        out.append([title, *(share(sum(map(complete, seen)), len(seen)) if x else []), *share(sum(map(passed, done)), len(done)), *(["" if met is None else f"{met:.0%}"] if x else []), money(mean([r["dollars"] for r in done])) if done else "", f"{minutes:.1f}" if minutes is not None else "", str(sum(r["results"].get(arm, {}).get("status") == "broken down" for r in rows))])
    return head, out


def beside(both: list[dict[str, Any]], other: str, name: str, good: Callable[[dict[str, Any]], bool], verb: str) -> str:
    """which of the two did better, and whether that may be chance"""
    hx, its = [good(r["hx"]) for r in both], [good(r[other]) for r in both]
    a, b = sum(x and not y for x, y in zip(hx, its)), sum(y and not x for x, y in zip(hx, its))
    word = "better than" if a > b else "worse than" if b > a else "as well as"
    out = f"HX did {word} {name}: {sum(hx)} {verb} with HX and {sum(its)} with {name}. "
    out += f"{a} {verb} only with HX, {b} only with {name}. " if a or b else "" if sum(hx) in (0, len(both)) else "They did so on the same ones. " if verb != "passed" else "They passed and failed on the same ones. "
    if a != b:
        p = by_chance(a, b)
        out += f"Chance alone would make a difference like this in {p:.0%} of such trials, so " + ("it probably is one." if p < CHANCE else "it may be none.")
    return out.strip()


def comparison(about: About, rows: list[Row], other: str) -> str:
    """HX beside another arm, on the changes that both have finished"""
    both = [r["results"] for r in rows if all(r["results"].get(a, {}).get("status") in ("passed", "failed") for a in ("hx", other))]
    name = called(about.titles[other])
    if not both:
        return f"HX and {name} have not finished the same change yet."
    seen = [r for r in both if points(r["hx"]) and points(r[other])] if about.examiner else []
    if seen:
        out = f"On the {many(len(seen), 'change')} that both have finished and the examiner has judged, {beside(seen, other, name, complete, 'could be merged')} Tests passed: {sum(passed(r['hx']) for r in seen)} with HX and {sum(passed(r[other]) for r in seen)} with {name}."
    else:
        out = f"On the {many(len(both), 'change')} that both have finished, {beside(both, other, name, passed, 'passed')}"
    cost, its_cost = mean([r["hx"]["dollars"] for r in both]), mean([r[other]["dollars"] for r in both])
    if cost is not None and its_cost:
        ratio = cost / its_cost
        out = out.strip() + f" A change cost {money(cost)} with HX and {money(its_cost)} with {name}" + (f", {ratio:.1f} times as much." if ratio >= 1.05 else f", {1 - ratio:.0%} less." if ratio <= 0.95 else ".")
    return out.strip()


def can_show(n: int) -> str:
    """what so many changes can show, and what not"""
    least = next(k for k in range(1, 50) if by_chance(k, 0) < CHANCE)
    if n < least:
        return f"{many(n, 'change')} can show that this works in your project and roughly what it costs, but not which arm is better: that takes at least {least} changes that only one of them gets right."
    low, high = wilson(round(n * 0.7), n)
    return f"{n} changes can show a large difference, namely when at least {least} are right with only one arm and none with only the other; they cannot show a small one, because an arm that passes {round(n * 0.7)} of {n} may in truth be right in {low:.0%} or in {high:.0%} of all cases."


def warning(about: About) -> str:
    """what stands right under the table, because it can turn the result around"""
    return f"Mind that the examiner and the reviewer of HX are the same model ({about.examiner}). HX is examined here by the model that has helped it, so its lead can look larger than it is. `--examiner` names another one." if about.helped else ""


def examination(about: About, rows: list[Row]) -> list[str]:
    """what "could be merged" means, and what it does not"""
    if not about.examiner:
        return []
    every = [v for row in rows for r in row["results"].values() for _, v in points(r) if v["readings"]]
    split, without = sum(len(v["readings"]) > 2 for v in every), sum(not row.get("must") for row in rows)
    out = [
        f"Could be merged means: the tests passed, and every must-have is met. The must-haves are what a maintainer would insist on. {about.examiner} has written them for each change from the real commit, before it saw any result, and a must-have that the real commit does not meet itself was dropped. They stand in `must-haves.md`, where you can correct them.",
        f"This is the judgement of a model and not of a maintainer. It can ask for too much and overlook a fault. It was not told who had made a change, and it read each one twice" + (f"; for {split} of {many(len(every), 'must-have')} the two readings disagreed, and a third one decided." if split else ", and the two readings agreed everywhere." if every else "."),
    ]
    if about.worked:
        out.append(f"The examiner is the model that did the work itself in: {', '.join(called(about.titles[a]) for a in about.worked)}. It does not know that, but a model may overlook in a change what it would have forgotten itself.")
    if without:
        out.append(f"{many(without, 'change')} had no must-haves, and this measure leaves out what has none.")
    return [*out, ("What the examiner has cost is not known." if about.examined is None else f"The examiner has cost ${about.examined:.2f}.") + " That is in no arm's price."]


def notes(about: About, rows: list[Row]) -> list[str]:
    """what has to be known to read the table"""
    out = [
        can_show(len(rows)),
        "Tests passed means: the tests that came with the change in the past pass. It does not mean that you would have merged it. Read some of the changes, they lie beside this report.",
        *examination(about, rows),
        f"HX has looked at {many(about.looked_at, 'commit')} that changed code and tests. " + (f"{sum(about.unfit.values())} of them could not be examined ({'; '.join(f'{n}: {why}' for why, n in about.unfit.items())}). " if about.unfit else "") + "So the trial says something about changes that bring their own tests, and little about others.",
        f"Every arm got the same request, a fresh copy of the project as it was before the change, and {about.minutes:g} minutes. The tests ran with `{about.test}`. A test that failed ran a second time. The small model has written the requests from the commits, and you could change them.",
    ]
    if late := sum(r["why"] == "The time was up." for row in rows for r in row["results"].values()):
        out.append(f"{many(late, 'run')} did not finish in time. What lay in the folder then was examined all the same.")
    if any(r["status"] == "broken down" for row in rows for r in row["results"].values()):
        out.append("Broken down means: the run ended without a result twice, for example because a service gave no answer. Such a run counts neither as passed nor as failed.")
    if about.public:
        out.append(f"This project is public ({about.public}). A model may know the finished change from its training, and it can fetch it from the internet. So the results can be too good, for every arm.")
    out.append(f"The whole trial has cost ${about.spent:.2f} at list prices, with the requests and the runs that broke down." + (" The price of some runs is not known; they are missing here." if about.unknown else "") + " What a plan covers is counted as well.")
    return out


def outside(rows: list[Row]) -> list[tuple[str, str, str]]:
    """(commit, arm, command) for everything that reached for the project itself"""
    return [(r["commit"], arm, x) for r in rows for arm, got in r["results"].items() for x in got.get("outside") or []]


INTEGRITY = "These commands reached for the project's own repository, its published package or your own folder, where the finished change can be found. Look at them before you believe the runs they belong to; the runs are counted as they ended."
NONE_OUTSIDE = "HX has found no command that reached for the project's own repository, its published package or your own folder. It sees the commands as they stand there, not what a script does inside, and nothing of what Antigravity does."


def cell(r: dict[str, Any] | None) -> str:
    if not r:
        return "not made yet"
    return f"{r['status']}{' *' if r.get('outside') else ''}{', ' + merging(r) if points(r) else ''}, {money(r['dollars'])}, {r['minutes']:.1f} min"


def lacking(r: dict[str, Any] | None) -> list[str]:
    """the must-haves that are missing, a line for each"""
    return [p + (f" ({v['why']})" if v["why"] else "") for p, v in points(r) if not v["met"]]


def merging(r: dict[str, Any]) -> str:
    return "could be merged" if complete(r) else f"{len(lacking(r))} of {many(len(points(r)), 'must-have')} missing" if lacking(r) else "nothing missing, but the tests fail"


def flat(text: str) -> str:
    return " ".join(text.split()).replace("|", "\\|").replace("<", "&lt;")


def markdown(about: About, rows: list[Row]) -> str:
    line = lambda cells: "| " + " | ".join(cells) + " |"  # noqa: E731
    head, body = table(about, rows)
    out = [f"# A trial of HX on {about.project}", "", f"{about.day}. {many(len(rows), 'change')} from the past of this project, made once more.", "", line(head), "|---|" + "---:|" * (len(head) - 1), *map(line, body), "", *([warning(about), ""] if about.helped else [])]
    out += [x for other in about.titles if other != "hx" for x in (comparison(about, rows, other), "")]
    out += ["## How to read this", "", *(f"- {n}" for n in notes(about, rows)), "", "## Every change", "", line(["Change", "Request", *(t.partition(" (")[0] for t in about.titles.values())]), "|---|---|" + "---|" * len(about.titles)]
    out += [line([f"{r['day']} `{r['commit'][:8]}` {flat(r['subject'])}", flat(r["request"]), *(cell(r["results"].get(a)) for a in about.titles)]) for r in rows]
    if about.examiner:
        out += ["", "## What is missing", ""]
        for r in rows:
            out += [f"### {r['day']} `{r['commit'][:8]}` {flat(r['subject'])}", ""]
            for arm, title in about.titles.items():
                got = r["results"].get(arm)
                if points(got):
                    out += [f"{title.partition(' (')[0]}: {merging(got)}{'.' if not lacking(got) else ':'}", "", *(f"- {flat(x)}" for x in lacking(got)), *([""] if lacking(got) else [])]
                else:
                    out += [f"{title.partition(' (')[0]}: not examined.", ""]
    out += ["", "What each run changed, its commands and the output of the tests lie in `runs/COMMIT/ARM`.", "", "## Did a model look for the solution?", ""]
    found = outside(rows)
    out += [INTEGRITY + " They are marked with * above.", "", *(f"- `{c[:8]}`, {called(about.titles[a])}: `` {' '.join(x.split())[:400]} ``" for c, a, x in found)] if found else [NONE_OUTSIDE]
    return "\n".join(out) + "\n"


STYLE = """:root{color-scheme:light dark;--ink:#1d1f23;--soft:#5c626b;--line:#d9dce1;--back:#fff;--good:#17693a;--bad:#a32a20;--code:#f3f4f6}
@media(prefers-color-scheme:dark){:root{--ink:#e7e9ec;--soft:#a2a8b1;--line:#393d44;--back:#17191c;--good:#6fcf97;--bad:#f08a80;--code:#24272c}}
*{box-sizing:border-box}body{margin:0;background:var(--back);color:var(--ink);font:16px/1.55 system-ui,sans-serif}main{max-width:1080px;margin:0 auto;padding:40px 20px 80px}
h1{font-size:28px;line-height:1.25;margin:0 0 4px}h2{font-size:20px;margin:40px 0 12px}p,li{max-width:76ch}.soft{color:var(--soft)}li{margin:0 0 8px}
.wide{overflow-x:auto}table{border-collapse:collapse;width:100%;margin:20px 0;font-size:15px}th,td{text-align:left;vertical-align:top;padding:9px 14px 9px 0;border-bottom:1px solid var(--line)}th{font-weight:600}
.sum td:not(:first-child),.sum th:not(:first-child){text-align:right;font-variant-numeric:tabular-nums}.each td:nth-child(2){min-width:300px;white-space:pre-line;overflow-wrap:anywhere}.each td:nth-child(1){min-width:150px}.each td:nth-child(n+3){min-width:125px}
.each .gaps td{white-space:normal;color:var(--soft);font-size:14px}.gaps p{margin:0 0 4px}.gaps ul{margin:0 0 10px;padding-left:20px}.gaps li{margin:0 0 3px}
.passed{color:var(--good);font-weight:600}.failed{color:var(--bad);font-weight:600}code{background:var(--code);padding:1px 5px;border-radius:4px;font-size:.88em;overflow-wrap:anywhere}a{color:inherit}"""


def html(about: About, rows: list[Row]) -> str:
    e = lambda s: escape(str(s))  # noqa: E731
    code = lambda s: "".join(f"<code>{e(x)}</code>" if i % 2 else e(x) for i, x in enumerate(s.split("`")))  # noqa: E731

    def shown(r: Row, arm: str) -> str:
        got = r["results"].get(arm)
        if not got:
            return '<span class="soft">not made yet</span>'
        at = f"runs/{r['commit']}/{arm.replace('/', '-')}"
        links = f'<br><a href="{e(at)}/change.diff">change</a>, <a href="{e(at)}/tests.txt">tests</a>' if got["status"] != "broken down" else f'<br><span class="soft">{e(got["why"])}</span>'
        judged = f'<br>{e(merging(got))}' if points(got) else ""
        return f'<span class="{e(got["status"].split()[0])}">{e(got["status"])}</span>{" *" if got.get("outside") else ""}{judged}<br>{money(got["dollars"])}, {got["minutes"]:.1f} min{links}'

    def gaps(r: Row) -> str:
        """a second row below a change: what each arm has left out"""
        some = "".join(f"<p>{e(about.titles[a].partition(' (')[0])}: {e(merging(r['results'][a]))}</p>" + (f"<ul>{''.join(f'<li>{e(x)}</li>' for x in found)}</ul>" if (found := lacking(r["results"][a])) else "") for a in about.titles if points(r["results"].get(a)))
        return f'<tr class="gaps"><td colspan="{2 + len(about.titles)}">{some}</td></tr>' if some else ""

    head, body = table(about, rows)
    row = lambda cells, tag: "<tr>" + "".join(f"<{tag}>{c}</{tag}>" for c in cells) + "</tr>"  # noqa: E731
    found = outside(rows)
    return "\n".join([
        f'<!doctype html>\n<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>A trial of HX on {e(about.project)}</title><style>{STYLE}</style></head><body><main>',
        f'<h1>A trial of HX on {e(about.project)}</h1><p class="soft">{e(about.day)}. {many(len(rows), "change")} from the past of this project, made once more.</p>',
        f'<div class="wide"><table class="sum">{row(map(e, head), "th")}{"".join(row(map(e, r), "td") for r in body)}</table></div>',
        *([f"<p><strong>{code(warning(about))}</strong></p>"] if about.helped else []),
        *(f"<p>{e(comparison(about, rows, other))}</p>" for other in about.titles if other != "hx"),
        "<h2>How to read this</h2><ul>" + "".join(f"<li>{code(n)}</li>" for n in notes(about, rows)) + "</ul>",
        f'<h2>Every change</h2><div class="wide"><table class="each">{row(["Change", "Request", *(e(t.partition(" (")[0]) for t in about.titles.values())], "th")}',
        *(row([f'{e(r["day"])}<br><code>{e(r["commit"][:8])}</code><br>{e(r["subject"])}', e(r["request"]), *(shown(r, a) for a in about.titles)], "td") + gaps(r) for r in rows),
        "</table></div><h2>Did a model look for the solution?</h2>",
        f"<p>{e(INTEGRITY)} They are marked with * above.</p><ul>" + "".join(f"<li><code>{e(c[:8])}</code>, {e(called(about.titles[a]))}: <code>{e(x[:400])}</code></li>" for c, a, x in found) + "</ul>" if found else f"<p>{e(NONE_OUTSIDE)}</p>",
        "</main></body></html>\n",
    ])
