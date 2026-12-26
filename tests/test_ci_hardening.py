"""Hash-pinned lock files match their inputs, and the CI workflows install only from them."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
ENTRY = re.compile(r"^(?P<name>[A-Za-z0-9._-]+)==(?P<version>[0-9][0-9A-Za-z.+-]*)(?: ; .+)? \\$")


LOCKS = ("requirements-lock.txt", "requirements-dev-lock.txt",
         "requirements-doc-audit-lock.txt", "requirements-graphify-lock.txt")
# The vulnerability scanner is deliberately unpinned so it always knows the newest advisories.
UNPINNED_TOOLS = ("python -m pip install pip-audit",)
# These jobs push with the checkout credentials (branch pruning, the graphify-maps publish).
CREDENTIAL_CHECKOUTS = {("prune-ci-images.yml", "prune"), ("graphify.yml", "publish")}


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _lock(name: str) -> dict[str, tuple[str, int]]:
    """Package -> (version, number of hashes) for every entry of a lock file."""
    found, current = {}, None
    for line in (ROOT / name).read_text(encoding="utf-8").splitlines():
        entry = ENTRY.match(line)
        if entry:
            current = _norm(entry["name"])
            found[current] = (entry["version"], 0)
        elif line.strip().startswith("--hash=sha256:") and current:
            found[current] = (found[current][0], found[current][1] + 1)
        elif line.strip() and not line.startswith(("#", " ")):
            raise AssertionError(f"{name}: line is not a hashed pin: {line!r}")
    return found


def _inputs(name: str) -> dict[str, str]:
    pins = (ln.strip() for ln in (ROOT / name).read_text(encoding="utf-8").splitlines())
    return {_norm(re.sub(r"\[.*\]", "", p.split("==")[0])): p.split("==")[1] for p in pins if p and not p.startswith("#")}


class LockFileTest(unittest.TestCase):
    def test_every_lock_entry_is_pinned_with_at_least_one_hash(self):
        for name in LOCKS:
            entries = _lock(name)
            self.assertTrue(entries, name)
            self.assertEqual([], [pkg for pkg, (_, hashes) in entries.items() if hashes < 1], name)

    def test_the_locks_hold_exactly_the_versions_the_input_files_name(self):
        for source, lock in (("requirements.txt", "requirements-lock.txt"),
                             ("requirements-dev.txt", "requirements-dev-lock.txt"),
                             ("requirements-doc-audit.txt", "requirements-doc-audit-lock.txt"),
                             ("requirements-graphify.txt", "requirements-graphify-lock.txt")):
            entries = _lock(lock)
            for package, version in _inputs(source).items():
                self.assertEqual(version, entries.get(package, (None,))[0], f"{package} in {lock}")

    def test_both_locks_agree_on_the_packages_they_share(self):
        runtime, dev = _lock("requirements-lock.txt"), _lock("requirements-dev-lock.txt")
        for package in runtime.keys() & dev.keys():
            self.assertEqual(runtime[package][0], dev[package][0], package)

    def test_the_shipped_transitive_packages_are_locked(self):
        entries = _lock("requirements-lock.txt")
        for package in ("cffi", "pycparser", "jaraco-classes", "jaraco-context", "jaraco-functools",
                        "more-itertools", "pywin32-ctypes", "shiboken6"):
            self.assertIn(package, entries)


def _jobs(name: str) -> dict[str, str]:
    """Job id -> its raw text, for one workflow file."""
    text = (WORKFLOWS / name).read_text(encoding="utf-8")
    body = text.split("\njobs:\n", 1)[1]
    parts = re.split(r"(?m)^  ([A-Za-z0-9_-]+):\n", body)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


class WorkflowHardeningTest(unittest.TestCase):
    def text(self, name: str) -> str:
        return (WORKFLOWS / name).read_text(encoding="utf-8")

    def workflows(self):
        return sorted(p.name for p in WORKFLOWS.glob("*.yml"))

    def test_dependencies_install_only_from_the_hashed_locks(self):
        for name in self.workflows():
            for line in self.text(name).splitlines():
                if "pip install" not in line or any(tool in line for tool in UNPINNED_TOOLS):
                    continue
                self.assertIn("--require-hashes", line, f"{name}: {line.strip()}")
                self.assertRegex(line, r"-r \S*requirements\S*-lock\.txt", f"{name}: {line.strip()}")
                self.assertNotRegex(line, r"-r \S*requirements(-dev)?\.txt", f"{name}: {line.strip()}")

    def test_every_external_action_is_pinned_to_a_full_commit_with_its_version(self):
        sources = [*WORKFLOWS.glob("*.yml"), *(ROOT / ".github" / "actions").glob("*/action.yml")]
        external = 0
        for path in sources:
            for line in path.read_text(encoding="utf-8").splitlines():
                use = re.match(r"\s*(?:- )?uses: (\S+)(.*)", line)
                if not use or use[1].startswith("./"):
                    continue
                external += 1
                self.assertRegex(use[1], r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$", f"{path.name}: {line.strip()}")
                self.assertRegex(use[2], r"^ # v\d+\.\d+\.\d+$", f"{path.name}: {line.strip()}")
        self.assertGreater(external, 0)

    def test_every_workflow_reads_by_default(self):
        for name in self.workflows():
            self.assertRegex(self.text(name), r"(?m)^permissions:\n  contents: (read|write)\n", name)
        for name in self.workflows():
            if name != "prune-ci-images.yml":
                self.assertRegex(self.text(name), r"(?m)^permissions:\n  contents: read\n", name)

    def test_checkout_keeps_no_token_unless_the_job_pushes_with_it(self):
        total = 0
        for name in self.workflows():
            for job, text in _jobs(name).items():
                for block in re.findall(r"uses: actions/checkout@[^\n]*\n((?:          .*\n|        with:\n)*)", text):
                    total += 1
                    if (name, job) in CREDENTIAL_CHECKOUTS:
                        self.assertNotIn("persist-credentials: false", block, f"{name}:{job}")
                    else:
                        self.assertIn("persist-credentials: false", block, f"{name}:{job}")
        self.assertGreater(total, 10)

    def test_only_the_publishing_jobs_may_write(self):
        writers = {}
        for name in self.workflows():
            jobs = _jobs(name)
            for job, text in jobs.items():
                if re.search(r"(?m)^    permissions:\n      contents: write", text):
                    writers.setdefault(name, []).append(job)
        self.assertEqual({"ci.yml": ["publish-windows-samples", "ui-audit"],
                          "graphify.yml": ["publish"], "w1-qt-diagnostic.yml": ["visual"]}, writers)

    def test_windows_samples_are_published_by_their_own_job_after_the_test_gate(self):
        jobs = _jobs("ci.yml")
        publish_call = "tools/publish_ci_images.sh print_win print-images-win print-samples"
        self.assertEqual(["publish-windows-samples"], [j for j, text in jobs.items() if publish_call in text])
        publisher = jobs["publish-windows-samples"]
        self.assertRegex(publisher, r"(?m)^    needs: test$")
        self.assertIn("name: print-samples-win", publisher)
        self.assertIn("actions/download-artifact@", publisher)
        shards = jobs["test-shards"]
        self.assertNotIn("contents: write", shards)
        self.assertNotIn("publish_ci_images", shards)
        self.assertIn("name: print-samples-win", shards)

    def test_required_check_names_are_unchanged(self):
        jobs = _jobs("ci.yml")
        self.assertTrue({"lint", "test-shards", "test", "build-windows", "ui-audit", "audit"} <= set(jobs))
        self.assertIn("name: test (${{ matrix.os }})", jobs["test"])
        self.assertRegex(jobs["test"], r"(?m)^    needs: test-shards$")


if __name__ == "__main__":
    unittest.main()
