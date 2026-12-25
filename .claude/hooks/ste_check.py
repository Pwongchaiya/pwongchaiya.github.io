"""PostToolUse hook: warn when a wiki page written to Obsidian breaks the STE style rules.
Also a command line check for the principal: --all (every wiki page) or --pages <vault paths>.

Reads the hook JSON on stdin. Checks only Projects/profile-site/ pages (not raw/). Prose and table cells.
Never blocks. Prints hits to Claude as extra context.
Self-check: python ste_check.py --selftest
"""
import json, os, re, sys

VAULT = os.environ.get("OBSIDIAN_VAULT_ROOT") or os.path.expanduser("~/OneDrive/Documents/Obsidian/Notes")
SCOPE = "Projects/profile-site/"
IMP = r"(Use|Add|Check|Open|Set|Append|Update|Read|Write|Put|Keep|Show|Stop|Change|Give|Ask|Run|Do|Never|Paste|Wait|Obey|Call|Delegate|Link|Start|Build|Replace|Verify|Report|Send|Return|Pass|Choose|Follow|Make|Take|Leave|Select|Find|Look|Click|Press|Save|Copy)"
PHRASAL = ["set up", "start up", "carry out", "look up", "fill in", "pick up", "give up", "turn on", "turn off",
           "check out", "find out", "sign in", "log in", "come up", "break down", "write down", "read through",
           "hand over", "go on", "point out", "back up", "roll out", "spin up", "opt in", "opt out", "kick off",
           "wrap up", "figure out", "work out"]
MARKETING = ["powerful", "seamless", "robust", "cutting-edge", "best-in-class", "innovative", "amazing", "stunning",
             "beautiful", "elegant", "effortless", "revolutionary", "world-class", "blazing", "sleek", "delightful",
             "compelling"]
IRREGULAR = "made|built|kept|found|sent|held|told|paid|sold|seen|set|put|run"  # A-24: more passive forms. No done, left or lost: they read as states
PASSIVE = re.compile(r"\b(?i:is|are|was|were|be|been|being)\s+(\w+ly\s+)?(\w{3,}(?i:ed|wn|en|nt)|(?i:%s))\b" % IRREGULAR)
NOT_PARTICIPLES = {"open", "often", "even", "then", "ten", "when", "between", "token", "tokens", "listen", "green",
                   "own", "down", "golden", "different", "current", "present", "absent", "silent", "recent",
                   "parent", "component", "agent", "moment", "content", "event", "comment", "element",
                   "statement", "document", "development", "management", "requirement", "environment",
                   "argument", "implement", "payment", "percent"}


def is_participle(m):
    """False for status words in capitals (DONE, FAILED) and for known non-participles."""
    w = m.group(2)
    return not w.isupper() and "_" not in w and w.lower() not in NOT_PARTICIPLES  # a code name such as bash_protected is not a verb


def check(text):
    """Return a list of (line number, rule, snippet) for one page."""
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    front = m.group(1) if m else ""
    body = text[m.end():] if m else text
    skip_cells = re.search(r"^\s+-\s+content\s*$", front, re.M) is not None  # site-copy pages
    body = re.sub(r"```.*?```", lambda x: "\n" * x.group(0).count("\n"), body, flags=re.S)
    body = re.sub(r"\[\[([^\]|]+)\|?[^\]]*\]\]", r"\1", body)
    hits = []
    offset = m.group(0).count("\n") if m else 0  # A-24: report line numbers of the file, not of the body
    for n, line in enumerate(body.splitlines(), offset + 1):
        t = line.strip()
        if not t or t.startswith("#") or re.match(r"^\|?[\s:\-|]+\|?$", t):
            continue
        low = t.lower()
        hits += [(n, "phrasal verb", p) for p in PHRASAL if re.search(r"\b" + p + r"\b", low)]
        hits += [(n, "marketing word", w) for w in MARKETING if w in low]
        if t.startswith("|"):
            for c in (x.strip() for x in t.strip("|").split("|")):
                if len(c.split()) > 25 and not skip_cells:
                    hits.append((n, "table cell over 25 words", c[:50]))
                if ";" in c:  # A-25: cell checks
                    hits.append((n, "semicolon (table cell)", c[:50]))
                for s in re.split(r"(?<=[.!?])\s+", c):
                    if 20 < len(s.split()) <= 25 and re.match(IMP + r"\b", s):
                        hits.append((n, "instruction over 20 words (table cell)", s[:50]))
                pm = next((x for x in PASSIVE.finditer(c) if is_participle(x)), None)
                if pm:
                    hits.append((n, "possible passive voice (table cell)", pm.group(0)))
            continue
        t = re.sub(r"^([-*]|\d+\.)\s+", "", t)
        if ";" in t:
            hits.append((n, "semicolon", t[:50]))
        for sent in re.split(r"(?<=[.!?])\s+", t):
            w = len(sent.split())
            if w < 2:
                continue
            if w > 25:
                hits.append((n, "sentence over 25 words (%d)" % w, sent[:50]))
            elif w > 20 and re.match(IMP + r"\b", sent):
                hits.append((n, "instruction over 20 words (%d)" % w, sent[:50]))
            pm = next((x for x in PASSIVE.finditer(sent) if is_participle(x)), None)
            if pm:
                hits.append((n, "possible passive voice", pm.group(0)))
    return hits


def in_scope(filepath):
    p = filepath.replace("\\", "/").lower()  # A-25: the Windows vault ignores case
    s = SCOPE.lower()
    return p.startswith(s) and not p.startswith(s + "raw/") and p.endswith(".md")

HIT_MESSAGE = "If you are the doc-writer, fix these hits now. Otherwise send them to the doc-writer."  # A-38
REQUIRED = ("type", "status", "domain", "tags", "created", "updated", "related")


def validate(text, names, is_wiki):
    """Return problems for one page: style hits, bad or missing properties, broken links."""
    import re as _re
    problems = ["%s: %s" % (h[1], h[2]) for h in check(text)]
    m = _re.match(r"---\n(.*?)\n---\n", text, _re.S)
    if not m:
        return problems + ["no properties block"]
    props = {}
    for line in m.group(1).splitlines():                      # tiny reader: top-level keys only
        if _re.match(r"^[A-Za-z_]+:", line):
            props[line.split(":", 1)[0]] = line.split(":", 1)[1].strip()
    if is_wiki:
        problems += ["missing property: " + k for k in REQUIRED if k not in props]
    for link in _re.findall(r"\[\[([^\]|#]+)", _re.sub(r"`[^`]*`", "", text)):   # skip links shown as code
        if link not in names and link != "page-name":
            problems.append("broken link: " + link)
    return problems


def cli(paths):
    """Check pages. Print one line per problem. Return the number of problems."""
    root = os.path.join(VAULT, *SCOPE.strip("/").split("/"))
    names = {os.path.splitext(f)[0] for _, _, fs in os.walk(root) for f in fs if f.endswith(".md")}
    if paths == ["--all"]:
        paths = []
        for d, _, fs in os.walk(root):
            rel = os.path.relpath(d, root).replace("\\", "/")
            if rel.split("/")[0] == "raw":
                continue
            paths += [os.path.join(d, f) for f in fs if f.endswith(".md") and f != "log.md"]
    else:
        paths = [os.path.join(VAULT, *p.replace("\\", "/").split("/")) for p in paths]
    total = 0
    for path in sorted(paths):
        rel = os.path.relpath(path, root).replace("\\", "/")
        for prob in validate(open(path, encoding="utf-8").read(), names, rel.startswith("wiki/")):
            print("%s: %s" % (rel, prob)); total += 1
    print("pages checked: %d | problems: %d" % (len(paths), total))
    return total


def main():
    data = json.load(sys.stdin)
    fp = (data.get("tool_input") or {}).get("filepath", "")
    if not in_scope(fp):
        return
    path = os.path.join(VAULT, *fp.split("/"))
    if not os.path.isfile(path):
        return
    tool_input = data.get("tool_input") or {}
    appended = str(data.get("tool_name", "")).endswith("append_content")
    # An append adds text to an old page (the log is append only). Check only the new text.
    text = tool_input.get("content", "") if appended else open(path, encoding="utf-8").read()
    hits = check(text)
    if hits:
        where = "the text this write added to %s" % fp if appended else fp
        lines = ["STE style check (ASD-STE100, about 80%%) found %d hit(s) in %s:" % (len(hits), where)]
        lines += ["  line %d: %s: \"%s\"" % h for h in hits[:10]]
        lines.append(HIT_MESSAGE)
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse",
                                                  "additionalContext": "\n".join(lines)}}))


def selftest():
    bad = "# T\n\nThe pages were checked by me; we set up the thing.\n\nThis is a powerful tool.\n"
    got = {h[1] for h in check(bad)}
    assert {"semicolon", "phrasal verb", "marketing word", "possible passive voice"} <= got, got
    long_sent = "Word " * 26 + "end."
    assert any("over 25" in h[1] for h in check(long_sent)), "long sentence not flagged"
    good = "# T\n\nI check the page. The agent returns a report.\n\n| A | B |\n|---|---|\n| one | two |\n"
    assert check(good) == [], check(good)
    cell = "| " + "word " * 26 + "|\n"
    assert check(cell) and check("---\ntags:\n  - content\n---\n" + cell) == []
    assert any("table cell" in h[1] for h in check("| 12 lock in line. 1 is marked |\n")), "table passive not flagged"
    assert check("| 12 lock in line. 1 carries the accent colour |\n") == []
    assert check("| Status is FAILED |\n") == [] and check("Status is FAILED.\n") == [], "status words flagged"
    assert check("The pages are checked by me.\n"), "lowercase passive missed"
    assert in_scope("Projects/profile-site/wiki/a.md") and not in_scope("Projects/profile-site/raw/a.md")
    assert not in_scope("Projects/other/a.md")
    assert check("They are bash_protected and obsidian_raw.\n") == [], "code name flagged as passive"
    assert check("The pages are checked by me.\n"), "plain passive still flagged"
    # A-24 and A-25, one case each
    assert in_scope("projects/Profile-Site/wiki/a.md") and not in_scope("PROJECTS/profile-site/RAW/a.md"), "path case"
    props_page = "---\ntype: t\n---\nFirst line.\nThe pages were checked by me.\n"
    assert [h[0] for h in check(props_page)] == [5], check(props_page)  # line 5 of the file, not line 2 of the body
    assert check("The report is made by the lead.\n"), "irregular passive missed"
    assert any("semicolon" in h[1] for h in check("| a; b |\n")), "semicolon in cell missed"
    assert any("instruction over 20" in h[1] for h in check("| " + "Check the page " + "and the file " * 6 + "now. |\n")), "cell instruction missed"
    # end to end: a bad page in a temp vault produces hook JSON, a good one prints nothing
    import io, tempfile, contextlib
    global VAULT
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, "Projects", "profile-site", "wiki"))
        page = os.path.join(d, "Projects", "profile-site", "wiki", "t.md")
        VAULT = d
        for text, expect in (("# T\n\nWe set up the pages.\n", True), ("# T\n\nI check the page.\n", False)):
            open(page, "w", encoding="utf-8").write(text)
            out, sys.stdin = io.StringIO(), io.StringIO(json.dumps({"tool_input": {"filepath": "Projects/profile-site/wiki/t.md"}}))
            with contextlib.redirect_stdout(out):
                main()
            assert bool(out.getvalue()) == expect, out.getvalue()
            if expect:
                ctx = json.loads(out.getvalue())["hookSpecificOutput"]["additionalContext"]
                assert "phrasal verb" in ctx
                assert ctx.endswith(HIT_MESSAGE) and "If you are the doc-writer" in ctx, ctx  # A-38
    # an append is checked on its new text only: an old bad line in the page does not count
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, "Projects", "profile-site"))
        page = os.path.join(d, "Projects", "profile-site", "log.md")
        open(page, "w", encoding="utf-8").write("## [x] fix | old\nWe set up the old entry.\n")
        VAULT = d
        for tool, content, expect in (("mcp__x__obsidian_append_content", "I check the page.\n", False),
                                      ("mcp__x__obsidian_append_content", "We set up the page.\n", True),
                                      ("mcp__x__obsidian_put_content", "I check the page.\n", True)):
            payload = {"tool_name": tool, "tool_input": {"filepath": "Projects/profile-site/log.md", "content": content}}
            out, sys.stdin = io.StringIO(), io.StringIO(json.dumps(payload))
            with contextlib.redirect_stdout(out):
                main()
            assert bool(out.getvalue()) == expect, (tool, content, out.getvalue())
    # command line mode on a temp vault: one good page, one bad page, one raw page that is skipped
    with tempfile.TemporaryDirectory() as d:
        base = os.path.join(d, "Projects", "profile-site")
        os.makedirs(os.path.join(base, "wiki")); os.makedirs(os.path.join(base, "raw"))
        props = "---\ntype: t\nstatus: draft\ndomain: x\ntags:\n  - a\ncreated: 1\nupdated: 1\nrelated:\n  - \"[[good]]\"\n---\n"
        open(os.path.join(base, "wiki", "good.md"), "w", encoding="utf-8").write(props + "I check the page.\n")
        open(os.path.join(base, "raw", "r.md"), "w", encoding="utf-8").write("We set up; things.\n")
        VAULT = d
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            assert cli(["--all"]) == 0, out.getvalue()
        open(os.path.join(base, "wiki", "bad.md"), "w", encoding="utf-8").write(props.replace("status: draft\n", "") + "We set up [[nowhere]].\n")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            assert cli(["--all"]) >= 3, out.getvalue()
        assert "missing property: status" in out.getvalue() and "broken link: nowhere" in out.getvalue()
    print("selftest ok")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    elif "--all" in sys.argv or "--pages" in sys.argv:
        args = [x for x in sys.argv[1:] if x not in ("--pages",)]
        sys.exit(1 if cli(args) else 0)
    else:
        main()
