"""Report only native function identifiers from a private GDB log."""
import re
import sys
from pathlib import Path

for line in Path(sys.argv[1]).read_text(encoding="utf-8", errors="replace").splitlines():
    match = re.match(r"^#(\d+)\s+(?:0x[0-9a-f]+\s+in\s+)?([A-Za-z_][A-Za-z0-9_:]*|\?\?)\s*\(", line)
    if match:
        print(f"FRAME {match.group(1)} {match.group(2)}")
    elif re.search(r"Program terminated with signal SIGSEGV\b", line):
        print("NATIVE_SIGNAL=SIGSEGV")
