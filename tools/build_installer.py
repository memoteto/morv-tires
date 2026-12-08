"""Build an explicitly test-only or owner-authorized commercial installer."""
import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from morv import VERSION  # noqa: E402


def command(iscc, *, test: bool, owner_public_key: str | None = None, root=ROOT):
    package = root / "dist" / "MorvTires"
    if (package / "BUILD_MODE.txt").read_text(encoding="utf-8").strip() != "commercial":
        raise ValueError("Only a licensed commercial build may become an installer.")
    built_key = bytes.fromhex((package / "PUBLIC_KEY.txt").read_text(encoding="ascii").strip())
    if len(built_key) != 32:
        raise ValueError("Invalid build public key.")
    args = [str(iscc), f"/DAppVersion={VERSION}"]
    if not test:
        if owner_public_key is None or bytes.fromhex(owner_public_key) != built_key:
            raise ValueError("The release key must match the key pinned into the executable.")
        args.append("/DReleaseBuild")
    return [*args, str(root / "tools" / "installer.iss")]


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--iscc", required=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--test", action="store_true")
    group.add_argument("--owner-public-key")
    options = parser.parse_args(argv)
    try:
        args = command(options.iscc, test=options.test, owner_public_key=options.owner_public_key)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    return subprocess.run(args, cwd=ROOT, check=False).returncode


if __name__ == "__main__":
    sys.exit(main())
