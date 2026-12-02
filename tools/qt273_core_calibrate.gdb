# Stop at the verified instruction in a live Qt call and capture a private core.
set pagination off
set print frame-arguments none
handle SIGTRAP stop print nopass
run
python
import gdb
import os
with open(os.environ["QT273_CALIBRATION_POINTER"], encoding="ascii") as source:
    expected = int(source.read().strip())
entry = int(gdb.parse_and_eval("(void *) &'QWidget::style() const'"))
bp = gdb.Breakpoint("*0x%x" % (entry + 0x11))
bp.condition = "$rdi == %d" % expected
gdb.execute("continue")
assert gdb.selected_frame().pc() == entry + 0x11
assert int(gdb.selected_frame().read_register("rdi")) == expected
gdb.execute("generate-core-file " + os.environ["QT273_CALIBRATION_CORE"])
print("QT273_CALIBRATION_CORE_WRITTEN")
end
