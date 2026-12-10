"""Skills Skein starts with, so it's useful on day one. Each is an ordinary skill: the user (or
Skein) can change or delete it, and a deleted one isn't put back. Several are Skein's own takes
on skills that ship with Nous Research's Hermes Agent."""

from __future__ import annotations

import json

from .config import Config
from .skills import SkillStore

STARTERS: dict[str, tuple[str, str]] = {
    "tidy-a-folder": (
        "Sort out a messy folder (Downloads, Desktop, a project) safely: plan first, move rather than delete",
        """\
1. List the folder (with sizes and dates) and group what's there: documents, pictures, installers,
   archives, duplicates, very old files.
2. Write the plan as a short table: which files go to which new subfolder, and what looks safe to
   throw away. Show it to the user and wait for their OK (ask_user with choices works well).
3. Move files into the subfolders. Never delete anything without a clear yes; put "throw away"
   candidates in a folder called `To delete` instead, so the user can check it.
4. Don't touch files currently being written, hidden files, or anything inside app bundles.
5. Report what moved where, and how much space the `To delete` folder would free.""",
    ),
    "action-items": (
        "Pull decisions, tasks, owners and deadlines out of meeting notes, a document, an email thread or a transcript",
        """\
1. Read the whole text first. For long files, read it in parts and keep notes as you go.
2. Collect four lists:
   - **Decisions**: what was agreed.
   - **Tasks**: what someone has to do. Who (if said), what, and by when (if said).
   - **Open questions**: things raised but not settled.
   - **Dates**: deadlines and meetings.
3. Quote or point to where each item came from (a heading, a timestamp, a line), so it can be checked.
   Never invent an owner or a date; write "not said" instead.
4. Put the tasks as a checklist, soonest deadline first. Offer to turn the dated ones into
   scheduled reminders.""",
    ),
    "weekly-review": (
        "A weekly reset: what got done, what's stuck, and a short plan for next week",
        """\
1. Gather the week: ask the user what's on their mind, look at notes or to-do files they point you
   to, recent files they changed, and for code projects `git log --since="1 week ago"`.
2. Sort it into: **Done**, **Still open** (with how long it's been open), **Stuck** (and why),
   **Dropped** (worth saying out loud).
3. Ask which 3 things matter most next week. Don't decide for them.
4. Write a one-page plan: the 3 priorities, the first step for each, and anything with a deadline.
5. Offer to schedule this review every week (the schedule tool, e.g. "every friday at 4pm").""",
    ),
    "price-watch": (
        "Watch the price of a product, flight or listing and tell the user when it drops below a target",
        """\
1. Get from the user: what exactly (a link is best), the target price, and how often to check.
2. Check the current price now (web search or web fetch; with a local model, `curl` the page and
   read the price from it). Note the shop, the price, the date and the link.
3. Keep a small log in `~/.skein/watch/<item>.md`: one line per check with date, price and link.
4. Set up a scheduled task with the schedule tool, written as a complete instruction:
   "Check the price of <item> at <link>. Add a line to <log file>. If it's below <target>, start
   your reply with 'PRICE DROP' and give the price and link; otherwise reply with one short line."
5. Never buy anything or fill in forms. Only report.""",
    ),
    "news-watch": (
        "Keep an eye on named companies, people or topics and send a short digest of what's actually new, with sources",
        """\
1. Agree on the topics (be specific: "Acme Corp earnings and product launches", not "Acme"),
   and how often (daily or weekly).
2. Search for news since the last digest. Prefer original sources (the company's own site,
   regulators, major papers) over aggregators.
3. Keep only what's new and material: skip rehashes, opinion pieces and anything already reported.
   Keep a list of what was already sent in `~/.skein/watch/<topic>-seen.md` to avoid repeats.
4. Write each item as one or two sentences plus its link and date. Say plainly when nothing
   happened ("Nothing new on Acme this week.").
5. Set it up as a scheduled task with the schedule tool so it arrives on its own.""",
    ),
    "plain-writing": (
        "Rewrite text so it sounds like a person wrote it: clear, specific, without AI-sounding filler",
        """\
1. Ask (or infer) who it's for and the tone: a friend, a boss, a customer.
2. Cut filler and stock phrases: "I hope this finds you well", "delve", "it's important to note",
   "in today's fast-paced world", "seamless", "leverage", "game-changer", lists of three for rhythm,
   and closing summaries that repeat the body.
3. Prefer short sentences, plain words and concrete details. Use contractions where they'd be spoken.
   Vary sentence length. Keep the writer's own phrases and opinions.
4. Don't add facts, claims or enthusiasm that weren't there. Keep names, numbers and links exactly.
5. Show the rewrite, then (briefly) the biggest changes, so the user can undo any they don't like.""",
    ),
    "cite-sources": (
        "Answer research questions with sources the user can check, and say clearly when something is uncertain",
        """\
1. Search for primary sources first: official sites, papers, documentation, data. Read the actual
   page rather than relying on the search snippet.
2. Every factual claim that matters gets a link right after it. No link, no claim: say "I couldn't
   find a source for this" instead.
3. Note dates: say how recent each source is, and prefer the newest for things that change.
4. When sources disagree, say so and show both.
5. End with a one-line confidence note: what's well established and what's still uncertain.""",
    ),
    "fix-a-problem": (
        "Find and fix the real cause of a bug, error or broken setup instead of guessing",
        """\
1. **Reproduce it.** Run the failing thing and read the whole error. Write down the exact steps.
2. **Narrow it down.** Change one thing at a time. Check recent changes (`git diff`, `git log`),
   versions, settings and paths. Read the code or config the error points to.
3. **Find the cause.** State it in one sentence before changing anything. If you can't, gather more
   evidence (logs, prints, a smaller test) instead of trying random fixes.
4. **Fix the cause**, not the symptom, with the smallest change that does it.
5. **Prove it.** Run the original steps again, plus any tests. Report: the cause, the fix, and how
   you checked it.""",
    ),
}

MARKER = ".starters.json"


def install(config: Config) -> list[str]:
    """Add starter skills that were never installed before. Returns the names added."""
    store = SkillStore(config)
    root = config.skills_dir
    root.mkdir(parents=True, exist_ok=True)
    marker = root / MARKER
    try:
        done = set(json.loads(marker.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        done = set()
    added = []
    for name, (description, body) in STARTERS.items():
        if name in done:
            continue
        if store.get(name) is None:
            store.save(name, description, body)
            added.append(name)
        done.add(name)
    marker.write_text(json.dumps(sorted(done)), encoding="utf-8")
    return added
