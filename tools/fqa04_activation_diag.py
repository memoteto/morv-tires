"""Select a diagnostic layout activation mask in a disposable CI checkout."""
import hashlib
import sys
from pathlib import Path

path = Path("morv/ui/frozen_table.py")
before = path.read_bytes()
source = before.decode("utf-8")
mask = int(sys.argv[1])
assert 0 <= mask <= 7
calls = (
    "        self.layout().activate()\n",
    "        self._fixed_box.layout().activate()\n",
    "        self._summary_box.layout().activate()\n",
)
comment = "        # Commit the gap geometry before the next scroll event can observe stale layout.\n"
assert source.count(comment + "".join(calls)) == 1
original = source.replace(comment + "".join(calls), "")
def blob(raw):
    return hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\x00" + raw).hexdigest()
assert blob(original.encode("utf-8")) == "e3b7c1cbafd7899ed740f2b71666f19a0fd819e5"
assert blob(before) == "31bbcd84c3f08a4a07e369c21e2c9b69f7b82141"
updated = source.replace(comment + "".join(calls),
                         "".join(call for i, call in enumerate(calls) if mask & (1 << i)))
path.write_bytes(updated.encode("utf-8"))
print("FQA04_MASK", mask, "source_blob", blob(path.read_bytes()), flush=True)
