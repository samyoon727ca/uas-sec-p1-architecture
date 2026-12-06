"""Unit tests that the hand-written docs agree with the workflow and the tools.

Each test keeps one audit item closed (overview/audit/closures.md): P1-02
(README names the tool behind each check), P1-12 (every source in
docs/references.md has a pinned version), P1-13 (data/README.md names every
tool that reads data/), P1-14 (the Java version matches CI), P1-15 (no
"Still open" item says it is closed), P1-10 (CI pins exact toolchain versions),
P1-11 (no deprecated package in the npm lockfiles, apart from a listed
exception) and A-33 (.gitattributes makes LF the default line ending).
"""
from __future__ import annotations

import csv
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "validate.yml"
WORKFLOWS = (WORKFLOW, ROOT / ".github" / "workflows" / "series-status.yml")
LOCKFILES = (ROOT / "brief" / "package-lock.json", ROOT / "overview" / "package-lock.json")

# Lockfile entries that npm marks deprecated and that stay for a stated reason.
# mathjax-full 3.2.2 is required by @marp-team/marp-core 4.4.0 (through
# marp-cli 4.5.1); replacing it means moving Marp, which P1-11 left out.
DEPRECATED_ALLOWED = {
    "brief/package-lock.json": {"node_modules/mathjax-full"},
}

# The tools/*.py that read files under data/. test_data_readers_list_is_complete
# fails if a tool that builds a path under data/ is missing here.
DATA_READERS = (
    "validate_trace.py",
    "render_views.py",
    "gen_sysml.py",
    "check_series_status.py",
    "fetch_series_status.py",
    "gen_overview.py",
)


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def readme_section(text: str, heading: str) -> str:
    """The body of a '## ' section, stopping at the next '## ' heading or a
    generated block, whose contents are not hand-written."""
    match = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |^<!-- BEGIN GENERATED|\Z)", text, re.M | re.S)
    if match is None:
        raise AssertionError(f"README.md has no '## {heading}' section")
    return match.group(1)


def still_open_items(text: str) -> list[str]:
    """The bullets of the list introduced by the README's 'Still open' line."""
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if "Still open" in line), None)
    if start is None:
        raise AssertionError("README.md has no 'Still open' list")
    items = []
    after_blank = True
    for line in lines[start + 1:]:
        if not line.strip():
            after_blank = True
            continue
        if line.startswith("- "):
            items.append(line)
        elif items and (
            line.startswith(("  ", "\t"))
            # An unindented wrap can continue the same bullet paragraph.
            or (not after_blank and not re.match(r" ?(?:#{1,6}(?:\s|$)|>|`{3,}|~{3,}|<!--)", line))
        ):
            items[-1] += " " + line.strip()
        else:
            break
        after_blank = False
    return items


CLOSURE_WORDS = re.compile(r"\b(?:closed\s+(?:by|in)|resolved|closes)\b", re.I)
OPEN_PREFIX = re.compile(
    r"\b(?:until|unless|if|when|once)\b|"
    r"(?:\b(?:not|never)|n['’]t)(?:\s+yet)?(?:\s+(?:be|been))?\s*$|"
    r"\b(?:to|will|would|could|can|may|might|should|must)\s+be\s*$",
    re.I,
)
VE_REF = re.compile(r"\bVE-\d+\b")


def says_closed(item: str) -> bool:
    """Look for a closure claim within its clause so 'not yet resolved' or
    'until VE-02 closes it' doesn't mask a separate affirmative claim."""
    for clause in re.split(r"[.,;:!?]|\b(?:and|but|or)\b", item, flags=re.I):
        for claim in CLOSURE_WORDS.finditer(clause):
            if OPEN_PREFIX.search(clause[:claim.start()]):
                continue
            if not re.search(r"\b(?:if|unless)\b", clause[claim.end():], re.I):
                return True
    return False


def verification_statuses(path: Path) -> dict[str, str]:
    """Map each ve_id in data/verification.csv to its status."""
    with path.open(encoding="utf-8", newline="") as f:
        return {row["ve_id"].strip(): row["status"].strip() for row in csv.DictReader(f)}


def still_open_problems(items: list[str], ve_statuses: dict[str, str]) -> list[str]:
    """Problems in README's 'Still open' bullets: wording that claims an item
    is closed, or a referenced VE that is already 'passed' (or unknown) in
    data/verification.csv."""
    problems = []
    for item in items:
        if says_closed(item):
            problems.append(f"says closed: {item}")
        for ve_id in dict.fromkeys(VE_REF.findall(item)):
            status = ve_statuses.get(ve_id)
            if status is None:
                problems.append(f"unknown {ve_id}: {item}")
            elif status == "passed":
                problems.append(f"{ve_id} is passed in data/verification.csv: {item}")
    return problems


# Java/JDK version mentions, including comparators (e.g. "Java >= 21") and
# trailing qualifiers (e.g. "JDK 21+", "Java 21 or newer", "Java 21 only").
JAVA_VERSION = re.compile(
    r"\b(?:Java|JDK)(?:\s*(>=?|<=?|[≥≤])\s*|\s+)(\d+)(?:u\d+|(?:\.\d+)*)\b"
    r"(\+|\s+(?:or\s+(?:later|newer)|only)\b)?",
    re.I,
)
SYSML_JAVA_REQUIREMENT = re.compile(r"\*\*Requirements\.\*\*[ \t]+(?:Java|JDK)[ \t]+\d+")


def java_version_problems(text: str, ci_major: str) -> list[str]:
    """Java/JDK version mentions in text that disagree with ci_major or add
    a comparator or qualifier such as '+', '>=', 'or later', 'or newer' or 'only'."""
    problems = []
    for m in JAVA_VERSION.finditer(text):
        prefix, major, suffix = m.groups()
        if major != ci_major or prefix is not None or suffix is not None:
            problems.append(m.group(0))
    return problems


def sources_pins(text: str) -> dict[str, str]:
    """The 'Version pinned' cell of each row of the '## Sources' table, by tag."""
    match = re.search(r"^## Sources\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    if match is None:
        raise AssertionError("docs/references.md has no '## Sources' section")
    section = match.group(1)
    rows = [line for line in section.splitlines() if line.startswith("|")]
    if len(rows) < 3:
        raise AssertionError("docs/references.md has no Sources table")
    header = [cell.strip() for cell in rows[0].strip("|").split("|")]
    column = header.index("Version pinned")
    pins = {}
    for row in rows[2:]:
        cells = [cell.strip() for cell in row.strip("|").split("|")]
        if len(cells) != len(header):
            raise AssertionError(f"Sources row has {len(cells)} cells, expected {len(header)}: {row}")
        pins[cells[0]] = cells[column]
    return pins


# A token a reader can retrieve a source at: a tag such as v1.2.3, a commit of
# 7 or more hex digits, a date (2026-10-02) or month (2026-08, December 2021),
# or a document revision ("Rev."). A bare year is not enough: "Latest (2026)"
# names no version a reader can find.
MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
VERSION_TOKEN = re.compile(
    r"\bv\d+(?:\.\d+)+\b|\b(?=[0-9a-f]*\d)[0-9a-f]{7,40}\b|"
    r"\b(?:19|20)\d{2}-(?:0[1-9]|1[0-2])(?:-(?:0[1-9]|[12]\d|3[01]))?\b|"
    rf"\b(?:{MONTHS})\s+(?:19|20)\d{{2}}\b|\bRev\."
)
# Words that name a moving target rather than a version.
FLOATING_WORDS = {"current", "stable", "same", "master", "main", "latest", "beta", "list", "docs", "at", "access", "time", "of"}


def pin_problem(pin: str) -> str | None:
    """Why a 'Version pinned' cell does not pin a version, or None if it does."""
    words = re.findall(r"[a-z]+", pin.lower())
    if not words or set(words) <= FLOATING_WORDS:
        return "names no version, only a moving target"
    if words[0] == "same":
        return "refers to another row; state the pin explicitly"
    if not VERSION_TOKEN.search(pin):
        return "has no tag, commit, date, month and year or 'Rev.'"
    return None


def toolchain_versions(text: str) -> list[tuple[str, str]]:
    """Each `<tool>-version:` input in a workflow (python-version, java-version,
    node-version, ...) with its value, quotes and trailing comment removed."""
    found = re.findall(r"^\s*(?:- )?([\w-]+-version):[ \t]*(.*?)[ \t]*(?:#.*)?$", text, re.M)
    return [(key, value.strip("\"'")) for key, value in found]


def is_exact_version(value: str) -> bool:
    """True for a full major.minor.patch version, such as 3.12.16, and not for a
    bare major ("21"), a major.minor ("3.12"), a wildcard ("3.12.x") or an alias."""
    return re.fullmatch(r"\d+\.\d+\.\d+", value) is not None


def workflow_tools() -> set[str]:
    """The scripts validate.yml runs: each `python tools/<x>.py` and each
    `<dir>/....sh` in a step's command, such as `tools/sysml/validate.sh` and
    `brief/build.sh` (not a quoted path, as inside hashFiles)."""
    workflow = read(WORKFLOW)
    tools = set(re.findall(r"\bpython3? (tools/[\w./-]+\.py)\b", workflow))
    tools |= set(re.findall(r"(?<![\w/'\"])([\w-]+/[\w./-]+\.sh)\b", workflow))
    return tools


class VerificationEvidenceTest(unittest.TestCase):
    """P1-02: each script validate.yml runs is named in README's Verification
    evidence, and each script named there is run by validate.yml."""

    def test_every_workflow_tool_is_named(self):
        tools = workflow_tools()
        self.assertIn("tools/sysml/validate.sh", tools)
        self.assertIn("tools/render_views.py", tools)
        self.assertIn("brief/build.sh", tools)
        self.assertIn("overview/build.sh", tools)
        section = readme_section(read(ROOT / "README.md"), "Verification evidence")
        missing = sorted(t for t in tools if t not in section)
        self.assertEqual(missing, [], "run by validate.yml but not named in README's Verification evidence")

    def test_every_named_tool_is_run_by_the_workflow(self):
        tools = workflow_tools()
        section = readme_section(read(ROOT / "README.md"), "Verification evidence")
        named = set(re.findall(r"(?<![\w/])(tools/[\w./-]+\.py|[\w-]+/[\w./-]+\.sh)\b", section))
        self.assertIn("tools/validate_trace.py", named)
        stale = sorted(t for t in named if t not in tools)
        self.assertEqual(stale, [], "named in README's Verification evidence but not run by validate.yml")


class ReferencesPinTest(unittest.TestCase):
    """P1-12: every row of the Sources table in docs/references.md pins a
    version a reader can retrieve."""

    def test_every_source_has_a_pin(self):
        pins = sources_pins(read(ROOT / "docs" / "references.md"))
        self.assertIn("[PX4-HARD]", pins)
        self.assertIn("[CMVP-140C]", pins)
        for tag, pin in pins.items():
            with self.subTest(source=tag):
                self.assertIsNone(pin_problem(pin), f"'Version pinned' is {pin!r}")

    def test_floating_pins_are_rejected(self):
        for pin in ("Current", "Stable", "Same", "`master` at access", "Current list", "Beta at time of access",
                    "`main` docs", "Same as PX4-SIGN, commit `b12d17f6`", "Latest release",
                    "Current as of 2026", "Latest (2026)", "Accessed 2026", "Release 2026-13"):
            with self.subTest(pin=pin):
                self.assertIsNotNone(pin_problem(pin))

    def test_retrievable_pins_are_accepted(self):
        for pin in ("`v5.1.5`", "Commit `2362c620`", "Posted 2026-05-18", "Rev. 1, December 2021",
                    "Accessed 2026-10-02", "Release `2026-08`", "November 2006"):
            with self.subTest(pin=pin):
                self.assertIsNone(pin_problem(pin))


class DataReadmeTest(unittest.TestCase):
    """P1-13: every tool that reads data/ is named in data/README.md."""

    def test_data_readers_list_is_complete(self):
        # A path joined onto "data", or a string literal "data" or "data/...".
        builds_data_path = re.compile(r'/ "data"|["\']data(?:/|["\'])')
        readers = sorted(p.name for p in (ROOT / "tools").glob("*.py") if builds_data_path.search(read(p)))
        self.assertTrue(readers)
        self.assertEqual(sorted(set(readers) - set(DATA_READERS)), [], "add these to DATA_READERS")

    def test_every_data_reader_is_named(self):
        text = read(ROOT / "data" / "README.md")
        missing = [name for name in DATA_READERS if f"tools/{name}" not in text]
        self.assertEqual(missing, [], "read data/ but are not named in data/README.md")


class JavaVersionTest(unittest.TestCase):
    """P1-14: the Java version the docs state is the one CI's setup-java runs."""

    def test_docs_state_ci_java_major(self):
        majors = set(re.findall(r'java-version:\s*"?(\d+)', read(WORKFLOW)))
        self.assertEqual(len(majors), 1, f"expected one java-version in validate.yml, found {majors}")
        (ci,) = majors
        sysml = read(ROOT / "model" / "sysml" / "README.md")
        self.assertRegex(sysml, SYSML_JAVA_REQUIREMENT)
        for path in (ROOT / "model" / "sysml" / "README.md", ROOT / "README.md", ROOT / "docs" / "GUIDE.md"):
            name = path.relative_to(ROOT).as_posix()
            text = read(path)
            with self.subTest(file=name):
                self.assertIsNotNone(JAVA_VERSION.search(text), f"no Java/JDK version found in {name}")
                self.assertEqual(
                    java_version_problems(text, ci),
                    [],
                    'state the version CI runs, without comparators or qualifiers ("+", ">=", "or later", "or newer", "only")',
                )

    def test_mismatched_and_qualified_java_versions_are_rejected(self):
        for text in (
            "Java 17",
            "JDK 17",
            "Java 21+",
            "JDK 21+",
            "Java 21 or later",
            "Java 21 or newer",
            "JDK 21 or newer",
            "Java 21 only",
            "JDK 21 only",
            "Java >= 21",
            "Java >=21",
            "Java>=21",
            "JDK >= 21",
            "Java ≥ 21",
            "Java > 20",
            "Java <= 21",
            "Java 21.0.13+",
        ):
            with self.subTest(text=text):
                self.assertTrue(java_version_problems(text, "21"))

    def test_update_version_is_checked_alongside_ci_version(self):
        text = "CI uses Java 21. Locally, use Java 8u402."
        self.assertEqual(java_version_problems(text, "21"), ["Java 8u402"])
        self.assertEqual(java_version_problems("JDK 8u402", "8"), [])

    def test_sysml_requirements_line_allows_jdk(self):
        self.assertRegex("- **Requirements.** JDK 21:", SYSML_JAVA_REQUIREMENT)
        self.assertNotRegex("- **Requirements.** See below.\nJDK 21", SYSML_JAVA_REQUIREMENT)

    def test_exact_ci_java_version_is_accepted(self):
        for text in (
            "Java 21",
            "JDK 21",
            "Java 21: CI runs Temurin 21, and other versions are untested.",
            "Java 21.0.13",
            "tools/sysml/ValidateSysML.java",
            "java-version: 21",
        ):
            with self.subTest(text=text):
                self.assertEqual(java_version_problems(text, "21"), [])


class ToolchainPinTest(unittest.TestCase):
    """P1-10: every setup-* action in the workflows runs an exact toolchain
    version, not one that floats by major or minor."""

    def test_every_toolchain_version_is_exact(self):
        keys = set()
        for path in WORKFLOWS:
            for key, value in toolchain_versions(read(path)):
                keys.add(key)
                with self.subTest(file=path.relative_to(ROOT).as_posix(), key=key):
                    self.assertTrue(is_exact_version(value), f"{key} is {value!r}; pin a full X.Y.Z version")
        self.assertLessEqual({"python-version", "java-version", "node-version"}, keys)

    def test_floating_versions_are_rejected(self):
        for value in ("3.12", "21", "22", "3.12.x", "22.x", "lts/*", "latest", "3.12.16-dev", ""):
            with self.subTest(value=value):
                self.assertFalse(is_exact_version(value))

    def test_parser_reads_quoted_unquoted_and_commented_values(self):
        text = ('      - uses: actions/setup-python@abc # v7\n        with:\n'
                '          python-version: "3.12"\n          java-version: 21 # LTS\n'
                "          node-version: '22.23.5'\n")
        self.assertEqual(toolchain_versions(text),
                         [("python-version", "3.12"), ("java-version", "21"), ("node-version", "22.23.5")])


class LockfileDeprecationTest(unittest.TestCase):
    """P1-11: no package in brief/'s or overview/'s package-lock.json is marked
    deprecated, apart from those listed in DEPRECATED_ALLOWED."""

    def test_no_deprecated_packages(self):
        for path in LOCKFILES:
            name = path.relative_to(ROOT).as_posix()
            packages = json.loads(read(path))["packages"]
            deprecated = {key for key, entry in packages.items() if "deprecated" in entry}
            allowed = DEPRECATED_ALLOWED.get(name, set())
            with self.subTest(file=name):
                self.assertEqual(sorted(deprecated - allowed), [], "deprecated in the lockfile")
                self.assertEqual(sorted(allowed - set(packages)), [], "remove from DEPRECATED_ALLOWED")

    def test_xmldom_is_not_deprecated(self):
        packages = json.loads(read(ROOT / "brief" / "package-lock.json"))["packages"]
        entry = packages["node_modules/@xmldom/xmldom"]
        self.assertNotIn("deprecated", entry)


class GitattributesTest(unittest.TestCase):
    """A-33: LF is the default line ending, set by the first rule of
    .gitattributes so the later -text and binary rules still override it."""

    def test_first_rule_sets_lf(self):
        rules = [line.strip() for line in read(ROOT / ".gitattributes").splitlines()
                 if line.strip() and not line.lstrip().startswith("#")]
        self.assertTrue(rules, ".gitattributes has no rules")
        self.assertEqual(rules[0], "* text=auto eol=lf")
        self.assertIn("*.pdf binary", rules)


class StillOpenTest(unittest.TestCase):
    """P1-15: nothing listed under README's 'Still open' says it is closed,
    and no VE it names is already passed in data/verification.csv."""

    def test_no_still_open_item_is_closed(self):
        items = still_open_items(read(ROOT / "README.md"))
        self.assertTrue(items, "the 'Still open' list is empty or not found")
        statuses = verification_statuses(ROOT / "data" / "verification.csv")
        self.assertIn("VE-02", statuses)
        self.assertEqual(still_open_problems(items, statuses), [])

    def test_closed_wording_is_rejected(self):
        statuses = {"VE-02": "partly evidenced"}
        for item in (
            "- **OI-01:** Closed by VE-02 in P3.",
            "- **OI-01:** closed by VE-02 in P3.",
            "- **OI-01:** Closes OI-01.",
            "- **OI-01:** VE-02 closes OI-01.",
            "- **OI-01:** Resolved by VE-02.",
            "- **OI-01:** Resolved in P3.",
            "- **OI-01:** Closed in P3.",
            "- **OI-01:** closed in P3.",
            "- **OI-01:** Not yet resolved, but VE-02 closes OI-01.",
        ):
            with self.subTest(item=item):
                self.assertTrue(still_open_problems([item], statuses))

    def test_checks_continuation_and_following_bullet(self):
        text = ("Still open:\n\n"
                "- First item.\n"
                "  Resolved by VE-02.\n\n"
                "- Second item. Closed in P3.\n\n"
                "Passed events elsewhere include VE-01.\n")
        problems = still_open_problems(still_open_items(text), {"VE-02": "partly evidenced"})
        self.assertEqual(problems, ["says closed: - First item. Resolved by VE-02.",
                                    "says closed: - Second item. Closed in P3."])

    def test_checks_unindented_continuation_and_following_bullet(self):
        text = ("Still open:\n\n"
                "- First item.\n"
                "Closed in P3.\n"
                "- Second item. Resolved by VE-02.\n"
                "## Verification evidence\n\n"
                "Events elsewhere include VE-01.\n")
        problems = still_open_problems(still_open_items(text), {"VE-02": "partly evidenced"})
        self.assertEqual(problems, ["says closed: - First item. Closed in P3.",
                                    "says closed: - Second item. Resolved by VE-02."])

    def test_passed_or_unknown_ve_is_rejected(self):
        self.assertTrue(still_open_problems(
            ["- **OI-01:** To be closed by VE-02 in P3."],
            {"VE-02": "passed"},
        ))
        self.assertTrue(still_open_problems(
            ["- **OI-01:** To be closed by VE-99 in P3."],
            {"VE-02": "partly evidenced"},
        ))

    def test_open_items_are_accepted(self):
        statuses = {"VE-01": "planned", "VE-02": "partly evidenced", "VE-03": "failed"}
        for item in (
            "- **OI-01:** To be closed by VE-02 in P3 (partly evidenced).",
            "- **OI-02:** Trade study in P3; to be closed in P3.",
            "- **OI-03:** To be resolved by VE-01; currently unresolved.",
            "- **OI-04:** Blocked by VE-03 failure.",
            "- **OI-01:** Not yet resolved. Awaiting VE-02.",
            "- **OI-01:** Remains open until VE-02 closes it.",
            "- **OI-01:** Hasn't yet been resolved by VE-02.",
        ):
            with self.subTest(item=item):
                self.assertEqual(still_open_problems([item], statuses), [])

    def test_condition_only_qualifies_its_own_clause(self):
        statuses = {"VE-02": "partly evidenced"}
        conditional = "- **OI-01:** VE-02 closes it only if its remaining steps pass."
        self.assertEqual(still_open_problems([conditional], statuses), [])

        closed = "- **OI-01:** OI-01 was closed by VE-02 and will reopen if the checklist changes."
        self.assertEqual(still_open_problems([closed], statuses), [f"says closed: {closed}"])


if __name__ == "__main__":
    unittest.main()
