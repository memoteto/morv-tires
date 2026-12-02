# Diagnostic gdb script for PR 273: inspect the faulting QWidget frame in a core; never merge.
set pagination off
set print pretty on
info sharedlibrary
info proc mappings
python
import gdb
try:
    print("FAULT_ADDR", gdb.parse_and_eval("$_siginfo._sifields._sigfault.si_addr"))
except gdb.error as error:
    print("FAULT_ADDR_UNAVAILABLE", error)
frame = gdb.newest_frame()
found = None
while frame is not None:
    if "QWidget::style" in (frame.name() or ""):
        found = frame
        break
    frame = frame.older()
if found is None:
    print("NO_STYLE_FRAME")
else:
    found.select()
    gdb.execute("frame")
    gdb.execute("info registers")
    gdb.execute("x/24i $pc-60")
    inferior = gdb.selected_inferior()
    for name in ("rax", "rbx", "rcx", "rdx", "rsi", "rdi", "rbp", "r8", "r9", "r10", "r11", "r12", "r13", "r14", "r15"):
        value = int(found.read_register(name)) & 0xFFFFFFFFFFFFFFFF
        try:
            raw = bytes(inferior.read_memory(value, 32))
        except gdb.error:
            print("REG", name, hex(value), "unreadable")
            continue
        words = [int.from_bytes(raw[i:i + 8], "little") for i in range(0, 32, 8)]
        try:
            sym = gdb.execute("info symbol 0x%x" % words[0], to_string=True).strip()
        except gdb.error:
            sym = "-"
        print("REG", name, hex(value), [hex(w) for w in words], "word0:", sym)
end
bt full 12
thread apply all bt 12
