"""Summarize Memcheck diagnostics without logging memory contents or addresses."""
import json
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path


def main():
    path = Path(sys.argv[1])
    counts = Counter()
    freed = 0
    complete = False
    if not path.is_file():
        print("MEMCHECK_XML_MISSING", flush=True)
        raise SystemExit(2)
    try:
        for _, node in ET.iterparse(path, events=("end",)):
            if node.tag == "error":
                kind = node.findtext("kind", "")
                counts[kind] += 1
                aux = " ".join(node.itertext())
                if kind in ("InvalidRead", "InvalidWrite") and "free'd" in aux:
                    freed += 1
                    stacks = [[{"function": f.findtext("fn", ""),
                                "object": Path(f.findtext("obj", "")).name}
                               for f in stack.findall("frame")[:20]]
                              for stack in node.findall("stack")]
                    print("FREED_BLOCK_ACCESS", json.dumps({"kind": kind, "stacks": stacks}), flush=True)
                node.clear()
            elif node.tag == "valgrindoutput":
                complete = True
    except ET.ParseError:
        print("MEMCHECK_XML_INCOMPLETE", flush=True)
    print("MEMCHECK_SUMMARY", json.dumps({"contexts": dict(counts),
                                           "freed_block_accesses": freed,
                                           "complete": complete}), flush=True)
    if not complete:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
