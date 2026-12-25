"""Hash-pinned lock files match their inputs, and the CI workflows install only from them."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
ENTRY = re.compile(r"^(?P<name>[A-Za-z0-9._-]+)==(?P<version>[0-9][0-9A-Za-z.+-]*)(?: ; .+)? \\$")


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
    return {_norm(p.split("==")[0]): p.split("==")[1] for p in pins if p and not p.startswith("#")}


class LockFileTest(unittest.TestCase):
    def test_every_lock_entry_is_pinned_with_at_least_one_hash(self):
        for name in ("requirements-lock.txt", "requirements-dev-lock.txt"):
            entries = _lock(name)
            self.assertTrue(entries, name)
            self.assertEqual([], [pkg for pkg, (_, hashes) in entries.items() if hashes < 1], name)

    def test_the_locks_hold_exactly_the_versions_the_input_files_name(self):
        for source, lock in (("requirements.txt", "requirements-lock.txt"),
                             ("requirements-dev.txt", "requirements-dev-lock.txt")):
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


class WorkflowHardeningTest(unittest.TestCase):
    def text(self, name: str) -> str:
        return (WORKFLOWS / name).read_text(encoding="utf-8")

    def test_dependencies_install_only_from_the_hashed_locks(self):
        for name in ("ci.yml", "commercial-build.yml"):
            for line in self.text(name).splitlines():
                if "pip install" in line and "-r " in line:
                    self.assertIn("--require-hashes", line, f"{name}: {line.strip()}")
                    self.assertNotRegex(line, r"-r requirements(-dev)?\.txt", f"{name}: {line.strip()}")

    def test_ci_reads_by_default_and_checkout_keeps_no_token(self):
        text = self.text("ci.yml")
        self.assertRegex(text, r"(?m)^permissions:\n  contents: read\n")
        checkouts = text.count("uses: actions/checkout@")
        self.assertGreater(checkouts, 0)
        self.assertEqual(checkouts, len(re.findall(
            r"uses: actions/checkout@v4\n        with:\n          persist-credentials: false", text)))

    def test_only_the_publishing_jobs_may_write(self):
        writers = re.findall(r"(?m)^  ([a-z0-9-]+):\n(?:(?!  [a-z0-9-]+:\n).*\n)*?    permissions:\n      contents: write",
                             self.text("ci.yml"))
        self.assertEqual(["test-shards", "ui-audit"], writers)


if __name__ == "__main__":
    unittest.main()
