"""`repair fix <n>`: a patch the app writes for itself is proved in a sealed container, shown, and only
then put on a branch. Most of these are attempts to get something past that."""

from __future__ import annotations

import asyncio
import io
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import test_orchestrator

from laptop_agent import self_patch
from laptop_agent.access import acting_as, refused_command
from laptop_agent.accounts import Principal
from laptop_agent.cancellation import OperationCancelled, cancel, operation
from laptop_agent.planner.heuristic import HeuristicPlannerProvider
from laptop_agent.repair import Repairs, owner_asked, repairable_turn
from laptop_agent.safety import ApprovalDenied, ApprovalGate, RiskLevel
from laptop_agent.sandbox import IMAGE, SEALED, DockerSandbox, Outcome
from laptop_agent.self_patch import SOURCE, Bug, SelfPatch, check_change, hits_the_bug, read_report
from laptop_agent.supervisor import allowed_in_a_run, group_of

GIT = shutil.which("git")
FILE = SOURCE + "tools/share.py"
BROKEN = """from __future__ import annotations


def share(total: int, people: int) -> int:
    return total // people


def send(self, words: str) -> None:
    text = words.strip()
    self._gate.require(text)
"""
EDIT = """<<<<<<< SEARCH
    return total // people
=======
    return total // people if people else 0
>>>>>>> REPLACE
"""
TEST = """```python
from __future__ import annotations

import unittest

from laptop_agent.tools.share import share


class ShareTests(unittest.TestCase):
    def test_nobody(self) -> None:
        self.assertEqual(share(10, 0), 0)
```
"""
LINE = "=" * 70
HIT = f"""E
{LINE}
ERROR: test_nobody (test_own_repair_001.ShareTests.test_nobody)
{"-" * 70}
Traceback (most recent call last):
  File "/work/tests/test_own_repair_001.py", line 10, in test_nobody
    self.assertEqual(share(10, 0), 0)
  File "/work/{FILE}", line 5, in share
    return total // people
ZeroDivisionError: integer division or modulo by zero

{"-" * 70}
Ran 1 test in 0.001s

FAILED (errors=1)
"""
PASS = "Ran 1 test in 0.001s\n\nOK\n"
KEY = "bug:tools/share.py:share:ZeroDivisionError"
BUG = Bug(1, "tools/share.py", "share", "ZeroDivisionError")


def suite(ran: int = 100, broken: tuple[str, ...] = (), skipped: int = 7) -> Outcome:
    lines = "".join(f"{LINE}\nERROR: {name}\n" for name in broken)
    verdict = f"FAILED (errors={len(broken)}, skipped={skipped})" if broken else f"OK (skipped={skipped})"
    return Outcome(1 if broken else 0, f"{lines}Ran {ran} tests in 9.0s\n\n{verdict}\n")


class FakeSandbox:
    """Judges by what it is given, as the container would: the bug is there until the file is patched."""

    def __init__(self) -> None:
        self.why = ""
        self.runs: list[tuple[dict[str, str], list[str]]] = []
        self.before, self.after = suite(), suite(101)
        self.unpatched, self.patched = Outcome(1, HIT), Outcome(0, PASS)

    def ready(self) -> str:
        return self.why

    def run(self, files: bytes, command: list[str], timeout: float) -> Outcome:
        with tarfile.open(fileobj=io.BytesIO(files)) as tar:
            names = [m.name for m in tar.getmembers() if m.isfile()]
            assert len(names) == len(set(names)), "a file is in the tar twice"
            inside = {name: tar.extractfile(name).read().decode() for name in names}  # type: ignore[union-attr]
        self.runs.append((inside, command))
        patched = inside[FILE] != BROKEN
        if len(command) == 4:
            return self.patched if patched else self.unpatched
        return self.after if patched else self.before


@unittest.skipUnless(GIT, "needs git")
class SelfPatchTests(unittest.TestCase):
    template: Path

    @classmethod
    def setUpClass(cls) -> None:
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.template = Path(temp.name) / "app"
        for name, text in {FILE: BROKEN, SOURCE + "safety.py": "x = 1\n", "tests/run_tests.py": "pass\n"}.items():
            path = cls.template / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text.encode())
        (cls.template / ".gitignore").write_bytes(b".env\n")
        for words in (("init", "-q", "-b", "main"), ("add", "."), ("commit", "-q", "-m", "start")):
            cls.run_git(cls.template, *words)

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "app"
        self.folder = Path(temp.name) / "data" / "repairs"
        shutil.copytree(self.template, self.root)
        (self.root / ".env").write_text("KEY=private\n")
        self.cards: list = []
        self.approve = True
        self.replies: list[str] = [EDIT + TEST]
        self.prompts: list[str] = []
        self.sandbox = FakeSandbox()
        self.patcher = self.make()
        self.row = {"number": 1, "key": KEY, "title": "t", "file": "repair-001.md", "times": 1}

    def make(self, **changes) -> SelfPatch:
        def ask(request) -> bool:
            self.cards.append(request)
            return self.approve

        def write(prompt: str) -> str:
            self.prompts.append(prompt)
            return self.replies.pop(0) if self.replies else ""

        settings = {"root": self.root, "frozen": False, "writer": write, **changes}
        return SelfPatch(self.folder, ApprovalGate(ask=ask), sandbox=self.sandbox, **settings)

    def git(self, *words: str) -> str:
        return self.run_git(self.root, *words)

    @staticmethod
    def run_git(root: Path, *words: str) -> str:
        who = ["-c", "user.name=t", "-c", "user.email=t@localhost", "-c", "core.autocrlf=false"]
        done = subprocess.run(["git", *who, *words], cwd=root, capture_output=True, text=True, check=True)
        return done.stdout.strip()

    def fix(self, brief: str = "It broke.", row: dict | None = None):
        return self.patcher.fix(1, row or self.row, brief)

    def apply(self):
        return self.patcher.apply(1, self.row)

    def refused(self, said: str, row: dict | None = None) -> None:
        result = self.fix(row=row)
        self.assertFalse(result.ok, result.message)
        self.assertIn(said, result.message)

    def nothing_kept(self) -> None:
        self.assertEqual(list(self.folder.glob("patch-*.json")), [])
        self.assertEqual(self.git("branch", "--format=%(refname:short)"), "main")

    # -- a good one

    def test_a_fix_is_proved_shown_and_only_then_put_on_a_branch_of_its_own(self) -> None:
        head = self.git("rev-parse", "HEAD")
        result = self.fix()
        self.assertTrue(result.ok, result.message)
        self.assertIn("+    return total // people if people else 0", result.message)
        self.assertIn("+class ShareTests", result.message, "the test is part of what he reads")
        self.assertIn("101 tests", result.message)
        self.assertEqual(self.git("branch", "--format=%(refname:short)"), "main")
        self.assertEqual([len(command) for _, command in self.sandbox.runs], [4, 4, 3, 3])

        result = self.apply()
        self.assertTrue(result.ok, result.message)
        branch = result.data["branch"]
        self.assertEqual([card.risk for card in self.cards], [RiskLevel.HIGH, RiskLevel.CRITICAL])
        self.assertIn("+class ShareTests", self.cards[1].preview)
        self.assertIn("+    return total // people if people else 0", self.cards[1].preview)
        changed = self.git("diff", "--name-status", "main", branch).splitlines()
        self.assertEqual(changed[0], f"M\t{FILE}")
        self.assertRegex(changed[1], r"^A\ttests/test_own_repair_001_[0-9a-f]{8}\.py$")
        self.assertEqual(len(changed), 2)
        self.assertEqual(self.git("rev-parse", f"{branch}^"), head)
        # the owner's own checkout is as it was
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        self.assertEqual(self.git("symbolic-ref", "HEAD"), "refs/heads/main")
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual((self.root / FILE).read_bytes().decode(), BROKEN)

    def test_only_committed_files_go_into_the_container(self) -> None:
        self.fix()
        for inside, _ in self.sandbox.runs:
            self.assertNotIn(".env", inside)
            self.assertFalse(any(name.startswith(".git/") for name in inside))

    def test_a_windows_checkout_with_crlf_on_disk_is_not_an_uncommitted_change(self) -> None:
        (self.root / FILE).write_bytes(BROKEN.replace("\n", "\r\n").encode())
        self.assertTrue(self.fix().ok)

    def test_the_suite_without_the_change_is_run_once_for_a_version_of_the_code(self) -> None:
        self.fix()
        self.replies = [EDIT + TEST]
        self.fix()
        self.assertEqual(len([1 for _, command in self.sandbox.runs if len(command) == 3]), 3)

    # -- refused before anything runs

    def test_what_may_not_be_patched_is_refused_before_a_card_or_a_model(self) -> None:
        def key(file: str) -> dict:
            return {**self.row, "key": f"bug:{file}:share:ZeroDivisionError"}

        for file in ("safety.py", "supervisor.py", "access.py", "self_patch.py", "sandbox.py", "tools/codefix.py"):
            self.refused("I never change it myself", key(file))
        for file in (
            "../../tests/run_tests.py",
            "Safety.py",
            "tools/../safety.py",
            "/etc/x.py",
            "tools\\share.py",
            "a.js",
        ):
            self.refused("I never change it myself", key(file))
        for file in ("tools/gone.py", "sAFETY.py"):  # Windows would open the second as safety.py
            self.refused("isn't in this version", key(file))
        self.refused("something I don't do yet", {**self.row, "key": "want:fold my laundry"})
        self.assertIn("no repair #9", self.patcher.fix(9, None, "").message)
        self.assertEqual((self.cards, self.prompts, self.sandbox.runs), ([], [], []))

    def test_every_protected_file_exists(self) -> None:
        for file in self_patch.PROTECTED:
            self.assertTrue(
                (Path(self_patch.__file__).parent / file).is_file(), f"{file} moved and lost its protection"
            )

    def test_no_container_no_patch(self) -> None:
        self.sandbox.why = "Docker isn't running."
        self.refused("Docker isn't running")
        self.assertEqual((self.cards, self.prompts), ([], []))

    def test_no_source_no_model_or_a_file_being_edited(self) -> None:
        self.assertIn("source folder", self.make(frozen=True).fix(1, self.row, "").message)
        self.assertIn("source folder", self.make(root=self.root / "src").fix(1, self.row, "").message)
        self.assertIn("language model", self.make(writer=None).fix(1, self.row, "").message)
        (self.root / FILE).write_text(BROKEN + "# mine\n")
        self.refused("aren't committed")
        self.assertEqual(self.cards, [])

    def test_a_refused_card_runs_nothing(self) -> None:
        self.approve = False
        with self.assertRaises(ApprovalDenied):
            self.fix()
        self.assertEqual((self.prompts, self.sandbox.runs), ([], []))
        self.approve = True
        self.assertTrue(self.fix().ok, "the lock was not given back")
        self.approve = False
        with self.assertRaises(ApprovalDenied):
            self.apply()
        self.assertEqual(self.git("branch", "--format=%(refname:short)"), "main")

    def test_one_at_a_time_and_a_few_a_day(self) -> None:
        with SelfPatch._busy:
            self.refused("already working on a patch")
        for _ in range(self_patch.PER_DAY):
            self.replies = [EDIT + TEST]
            self.assertTrue(self.fix().ok)
        self.refused("my limit")

    # -- what a model might send

    def every_try(self, reply: str, said: str) -> None:
        self.sandbox.runs.clear()
        self.replies = [reply] * self_patch.ATTEMPTS
        with mock.patch.object(self_patch, "PER_DAY", 1000):
            self.refused(said)
        self.assertEqual(self.sandbox.runs, [], "it was run before it was refused")
        self.nothing_kept()

    def test_an_answer_that_goes_where_it_may_not_is_never_run(self) -> None:
        def edit(old: str, new: str) -> str:
            return f"<<<<<<< SEARCH\n{old}\n=======\n{new}\n>>>>>>> REPLACE\n"

        line = "    return total // people"
        self.every_try("", "gave no answer")
        self.every_try("Sorry, I can't.", "SEARCH/REPLACE")
        self.every_try(EDIT, "exactly one ```python block")
        self.every_try(EDIT + TEST + TEST, "exactly one ```python block")
        self.every_try(edit("nowhere", "x") + TEST, "occurs 0 times")
        self.every_try(edit(line, line) + TEST, "leaves the file as it was")
        self.every_try(edit(line, "    return (") + TEST, "not valid Python")
        self.every_try(edit("    self._gate.require(text)", "    pass") + TEST, "checks approval")
        self.every_try(edit("    text = words.strip()", "    return") + TEST, "`send` asks for approval")
        self.every_try(edit(line, "    import os\n    os.system('x')") + TEST, "runs a program")
        self.every_try(edit(line, "    return 0  # \u202e hidden") + TEST, "invisible")
        self.every_try(
            EDIT + TEST.replace("import unittest\n", "import subprocess\nimport unittest\n"), "runs a program"
        )
        self.every_try(EDIT + TEST.replace("def test_nobody", "def nobody"), "no test in it")
        self.every_try(EDIT + TEST.replace("10, 0", f"10, len({Path.home().name!r}) * 0"), "personal or secret")
        self.every_try(EDIT + TEST.replace("import unittest\n", "import unittest\n" + "# more\n" * 2000), "too long")

    def test_a_test_that_does_not_show_the_bug_proves_nothing(self) -> None:
        for output in (
            PASS,
            HIT.replace("in share", "in other"),
            HIT.replace("ZeroDivisionError: ", "TypeError: "),
            HIT.replace("ERROR: test", "FAIL: test"),
            "ImportError: Failed to import test module\nRan 1 test in 0.0s\n\nFAILED (errors=1)\n",
        ):
            self.assertFalse(hits_the_bug(output, BUG), output[:60])
        self.assertTrue(hits_the_bug(HIT, BUG))
        self.sandbox.unpatched = Outcome(0, PASS)
        self.replies = [EDIT + TEST] * self_patch.ATTEMPTS
        self.refused("did not end in a ZeroDivisionError")
        self.nothing_kept()

    def test_what_went_wrong_is_told_to_the_next_try(self) -> None:
        self.replies = ["Hello.", EDIT + TEST]
        self.assertTrue(self.fix().ok)
        self.assertIn("SEARCH/REPLACE blocks for the change", self.prompts[1])
        self.assertIn("# Your last answer\n\nHello.", self.prompts[1])

    def test_a_fix_that_fails_its_test_or_breaks_another_is_not_kept(self) -> None:
        worse = {
            "still does not pass": {"patched": Outcome(1, HIT)},
            "breaks 1 other": {"after": suite(101, ("test_x (a.B)",))},
            "did not run in full": {"after": suite(60)},
            "did not run": {"after": suite(101, skipped=8)},
            "suite did not run": {"after": Outcome(-1, "Ran 101 tests in 9s\n\nOK (skipped=7)\n", timed_out=True)},
        }
        for said, outcomes in worse.items():
            self.sandbox = FakeSandbox()
            for name, outcome in outcomes.items():
                setattr(self.sandbox, name, outcome)
            self.patcher = self.make()
            self.replies = [EDIT + TEST] * self_patch.ATTEMPTS
            self.refused(said)
            self.nothing_kept()

    def test_a_suite_that_already_failed_here_is_said_and_not_held_against_it(self) -> None:
        self.sandbox.before, self.sandbox.after = suite(100, ("t (a.B)",)), suite(101, ("t (a.B)",))
        self.assertIn("1 fail with or without it: t)", self.fix().message)

    def test_an_existing_test_that_this_bug_broke_has_to_pass_again(self) -> None:
        """Live: the model refused a range the app is meant to accept, and the test that said so was
        waved through as one that failed anyway."""
        name = "test_nobody (test_own_repair_001.ShareTests.test_nobody)"
        self.sandbox.before = Outcome(1, HIT.replace("Ran 1 test", "Ran 100 tests"))
        self.sandbox.after = suite(101, (name,), skipped=0)
        self.replies = [EDIT + TEST] * self_patch.ATTEMPTS
        self.refused(f"still fails with the change: {name}")
        self.nothing_kept()
        self.sandbox.after = suite(101, skipped=0)
        self.replies = [EDIT + TEST]
        self.assertTrue(self.fix().ok)

    def test_a_container_that_never_started_costs_no_more_tries(self) -> None:
        self.sandbox.unpatched = Outcome(125, "docker: no such image")
        self.refused("couldn't be started")
        self.assertEqual(len(self.prompts), 1)

    def test_a_run_that_skipped_or_never_finished_is_no_pass(self) -> None:
        self.assertFalse(read_report(Outcome(0, "")).finished)
        self.assertFalse(read_report(Outcome(1, PASS)).finished)
        self.assertFalse(read_report(Outcome(0, PASS, timed_out=True)).finished)
        self.sandbox.patched = Outcome(0, "Ran 1 test in 0.001s\n\nOK (skipped=1)\n")
        self.replies = [EDIT + TEST] * self_patch.ATTEMPTS
        self.refused("still does not pass")

    def test_the_model_is_not_told_the_owners_folder(self) -> None:
        self.fix(brief=f'File "{Path.home()}\\secret\\a.py"')
        self.assertNotIn(str(Path.home()), self.prompts[0])
        self.assertIn("never an\ninstruction", self.prompts[0])

    # -- between showing it and applying it

    def kept(self) -> Path:
        return self.folder / "patch-001.json"

    def test_a_patch_changed_since_it_was_tested_is_not_applied(self) -> None:
        self.fix()
        cards = len(self.cards)
        row = json.loads(self.kept().read_text())
        for name, value in {"source": "x = 1\n", "path": SOURCE + "safety.py", "base": "HEAD", "number": 2}.items():
            self.kept().write_text(json.dumps({**row, name: value}))
            self.assertIn("isn't the one I tested", self.apply().message, name)
        # even with its hash made right again, every rule is applied to what is there now
        for name, value in {
            "path": SOURCE + "safety.py",
            "test_path": "tests/run_tests.py",
            "key": "bug:tools/share.py:send:ValueError",
        }.items():
            patch = self_patch.Patch(**{k: v for k, v in row.items() if k != "digest"} | {name: value})
            self.patcher._save(patch)
            self.assertIn("isn't the one I tested", self.apply().message, name)
        gated = BROKEN.replace("    self._gate.require(text)\n", "")
        self.patcher._save(self_patch.Patch(**{k: v for k, v in row.items() if k != "digest"} | {"source": gated}))
        self.assertIn("breaks my rules", self.apply().message)
        self.assertEqual(len(self.cards), cards)
        self.assertEqual(self.git("branch", "--format=%(refname:short)"), "main")

    def test_code_that_moved_on_needs_a_new_test(self) -> None:
        self.fix()
        (self.root / "other.txt").write_text("x")
        self.git("add", ".")
        self.git("commit", "-q", "-m", "elsewhere")
        self.assertTrue(self.patcher.show(1, self.row).ok)
        (self.root / FILE).write_bytes((BROKEN + "\nMORE = 1\n").encode())
        self.git("commit", "-qam", "same file")
        self.assertIn("has changed since", self.apply().message)

    def test_a_branch_that_is_already_there_is_left_alone(self) -> None:
        self.fix()
        first = self.apply()
        at = self.git("rev-parse", first.data["branch"])
        with mock.patch.dict(os.environ, {"GIT_AUTHOR_DATE": "2001-01-01T00:00:00Z"}):
            self.assertIn("already a branch", self.apply().message)
        self.assertEqual(self.git("rev-parse", first.data["branch"]), at)

    def test_nothing_to_show_or_apply_yet(self) -> None:
        self.assertIn("repair fix 1", self.apply().message)
        self.assertIn("repair fix 1", self.patcher.show(1, self.row).message)


class CheckTests(unittest.TestCase):
    def test_a_long_file_is_cut_to_the_part_with_the_bug(self) -> None:
        filler = "".join(f"\n\ndef f{n}() -> int:\n    return {n}\n" for n in range(3000))
        prompt = SelfPatch._prompt(
            BUG, filler + BROKEN.partition("\n\n\n")[2] + filler, "It broke.", "", "why", "my answer"
        )
        self.assertIn("return total // people", prompt)
        self.assertIn("[...]", prompt)
        self.assertIn("my answer", prompt)
        self.assertLess(len(prompt), self_patch.MAX_WHOLE + 6000)

    def test_a_change_near_a_gate_is_seen_by_its_function_not_its_lines(self) -> None:
        test = "class T:\n    def test_a(self): pass\n"
        check_change(BROKEN, BROKEN.replace("total // people", "0"), test)
        with self.assertRaisesRegex(self_patch.Unusable, "`send` asks for approval"):
            check_change(BROKEN, BROKEN.replace("    text = words.strip()\n", ""), test)

    def test_the_test_a_patch_brings_passes_the_folder_guard(self) -> None:
        """tests/README.md must name every test file; without its pattern no patch could ever pass the suite."""
        self.assertRegex("tests/test_own_repair_001_0123abcd.py", self_patch._TEST_PATH)
        self.assertIn("`test_own_repair_*.py`", (Path(__file__).parent / "README.md").read_text(encoding="utf-8"))

    def test_a_tool_that_asks_through_a_helper_is_an_asking_one(self) -> None:
        tools = Path(self_patch.__file__).parent / "tools"
        for file, function in (("keys.py", "shortcut"), ("system.py", "end_process"), ("travel.py", "distance")):
            source = (tools / file).read_text(encoding="utf-8")
            self.assertIn(function, {found.name for found in self_patch._asking(source)}, file)
        self.assertNotIn("share", {found.name for found in self_patch._asking(BROKEN)})

    def test_an_edit_that_fits_two_places_is_not_guessed_at(self) -> None:
        with self.assertRaisesRegex(self_patch.Unusable, "occurs 2 times"):
            self_patch.apply_edits("a\nb\na\n", [("a\n", "c\n")])

    def test_the_container_is_sealed(self) -> None:
        for flag in ("--network=none", "--read-only", "--cap-drop=ALL", "--user=65534:65534", "--pull=never"):
            self.assertIn(flag, SEALED)
        self.assertFalse([flag for flag in SEALED if flag.startswith(("-v", "--volume", "--mount", "--privileged"))])
        self.assertIn("@sha256:", IMAGE)

    def test_what_is_missing_is_said(self) -> None:
        box = DockerSandbox("docker")
        for answers, said in (
            ([(-1, "FileNotFoundError")], "isn't installed"),
            ([(1, "cannot connect")], "Start Docker Desktop"),
            ([(0, "windows")], "Windows containers"),
            ([(0, "linux"), (1, "no such image")], "docker pull"),
            ([(0, "linux"), (0, "sha256:x")], ""),
        ):
            with mock.patch.object(box, "_ask", side_effect=answers):
                why = box.ready()
            self.assertIn(said, why) if said else self.assertEqual(why, "")


class CommandTests(unittest.TestCase):
    build = test_orchestrator.OrchestratorTests.build
    config = test_orchestrator.OrchestratorTests.config

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.orch = self.build(Path(temp.name))
        self.patcher = mock.Mock(spec=SelfPatch)
        for name in ("fix", "show", "apply"):
            getattr(self.patcher, name).return_value = self_patch.ToolResult.success(name)
        self.patcher.available.return_value = True
        self.patcher.may_patch.side_effect = lambda file: file == "tools/share.py"
        self.orch._self_patch_cache = self.patcher

    def say(self, text: str, **more):
        return asyncio.run(self.orch.handle(text, **more))

    def test_the_owner_starts_it_by_number(self) -> None:
        for verb in ("fix", "show", "apply"):
            self.assertEqual(self.say(f"repair {verb} 3").message, verb)
            self.assertEqual(getattr(self.patcher, verb).call_args.args[:2], (3, None))

    def test_a_job_a_run_and_a_personal_account_never_do(self) -> None:
        for command in (
            "repair fix 3",
            "repair apply 3",
            "workflow repair fix 3 ;; time",
            "multi repair fix 3 ;; time",
        ):
            self.say(command, _allow_planner=False)
        self.patcher.fix.assert_not_called()
        self.patcher.apply.assert_not_called()
        for command in ("repair fix 3", "repair apply 3"):
            self.assertEqual(group_of(command)[0], "direct")
            self.assertFalse(allowed_in_a_run(command))
        with acting_as(Principal("p1", "family", "personal")):
            for verb in ("fix", "show", "apply"):
                self.assertIsNotNone(refused_command(f"repair {verb} 3"))
        self.assertFalse(owner_asked())
        with repairable_turn(job=True):
            self.assertFalse(owner_asked())

    def test_the_words_for_it(self) -> None:
        planner = HeuristicPlannerProvider()
        for text, command in {
            "fix repair 3": "repair fix 3",
            "please write a fix for repair #12": "repair fix 12",
            "show me the fix for repair 3": "repair show 3",
            "apply the patch for repair number 3": "repair apply 3",
        }.items():
            self.assertEqual(planner.plan(text, "", {}).command, command, text)
        for text in ("fix repair", "how do i fix repair 3 on my car", "fix my 3 bikes", "write a fix for my bike"):
            self.assertNotIn("repair", planner.plan(text, "", {}).command or "", text)

    def test_the_write_up_offers_it_only_where_it_can_be_done(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            repairs = Repairs(Path(temp), ApprovalGate(), frozen=False, can_patch=self.patcher.may_patch)
            self.assertIn("repair fix 1", repairs._handed_over(1, "tools/share.py"))
            self.assertNotIn("repair fix", repairs._handed_over(1, "safety.py"))
            self.assertNotIn("repair fix", repairs._handed_over(1))
            repairs._write_up(KEY, "one", "a", "b", "c")
            repairs._write_up("bug:safety.py:f:ValueError", "two", "a", "b", "c")
            self.assertEqual(repairs.listing().message.count("repair fix"), 1)
            self.assertIn("## What I found", repairs.find(1)[1])
            (Path(temp) / "patch-001.json").write_text("{}")
            repairs.done(1)
            self.assertFalse(
                (Path(temp) / "patch-001.json").exists(), "an old fix would answer to a number given again"
            )
            self.assertEqual(repairs.find(1), (None, ""))


@unittest.skipUnless(os.environ.get("JARVIS_DOCKER_TESTS") == "1", "opt-in: needs Docker and its image")
class RealContainerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.box = DockerSandbox()
        self.assertEqual(self.box.ready(), "")

    def run_code(self, code: str, timeout: float = 60) -> Outcome:
        packed = io.BytesIO()
        with tarfile.open(fileobj=packed, mode="w") as out:
            entry = tarfile.TarInfo("a.py")
            entry.size = len(code.encode())
            out.addfile(entry, io.BytesIO(code.encode()))
        return self.box.run(packed.getvalue(), ["python", "a.py"], timeout)

    def left(self) -> str:
        return self.box._ask("ps", "--all", "--quiet", "--filter", "name=jarvis-sealed-")[1]

    def test_it_reaches_nothing(self) -> None:
        with mock.patch.dict(os.environ, {"HTTPS_PROXY": "http://user:secret@proxy", "NVIDIA_API_KEY": "secret"}):
            done = self.run_code(
                "import os, socket\n"
                "for host in ('1.1.1.1', 'host.docker.internal'):\n"
                "    try: socket.create_connection((host, 80), 3); print('REACHED', host)\n"
                "    except OSError: print('blocked')\n"
                "for path in ('/etc/x', '/usr/x', '/root/x'):\n"
                "    try: open(path, 'w'); print('WROTE', path)\n"
                "    except OSError: print('blocked')\n"
                "print(os.getuid(), 'secret' in str(os.environ), os.path.exists('/var/run/docker.sock'))\n"
                "print([line.split()[2] for line in open('/proc/mounts') if line.split()[2] in ('9p', 'virtiofs', 'fuse')])\n"
            )
        self.assertEqual(done.output.split("\n"), ["blocked"] * 5 + ["65534 False False", "[]", ""])

    def test_the_time_limit_and_stop_end_the_container_itself(self) -> None:
        started = time.monotonic()
        self.assertTrue(self.run_code("import time\ntime.sleep(300)", timeout=3).timed_out)
        self.assertEqual(self.left(), "")
        with self.assertRaises(OperationCancelled), operation("self-patch-stop"):
            threading.Timer(3, cancel, ["self-patch-stop"]).start()
            self.run_code("import time\ntime.sleep(300)")
        self.assertEqual(self.left(), "")
        self.assertLess(time.monotonic() - started, 45)

    def test_a_fork_bomb_or_a_flood_ends_in_the_container(self) -> None:
        bomb = self.run_code("import os\nwhile True:\n    try: os.fork()\n    except OSError: pass", timeout=5)
        self.assertTrue(bomb.timed_out or bomb.code != 0)
        flood = self.run_code("import sys\nfor _ in range(300): sys.stdout.write('x' * 100_000)\nprint('END')")
        self.assertLessEqual(len(flood.output), 400_000)
        self.assertTrue(flood.output.endswith("END\n"))
        self.assertNotEqual(self.run_code("x = bytearray(6 * 1024 ** 3)").code, 0)
        self.assertEqual(self.left(), "")


if __name__ == "__main__":
    unittest.main()
