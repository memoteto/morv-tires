# Diagnostic only: classify the known faulting Qt instruction without exposing memory.
set pagination off
set print frame-arguments none
python
import gdb
import os
import re

def emit(key, value):
    print("QT273_" + key + "=" + str(value).lower())

def pointer(inferior, address):
    try:
        return int.from_bytes(bytes(inferior.read_memory(address, 8)), "little")
    except (gdb.MemoryError, gdb.error):
        return None

def inspect():
    frame = gdb.newest_frame()
    while frame is not None and "QWidget::style" not in (frame.name() or ""):
        frame = frame.older()
    if frame is None:
        emit("STYLE_FRAME", "absent")
        return
    emit("STYLE_FRAME", "present")
    frame.select()
    pc = frame.pc()
    module = gdb.solib_name(pc)
    expected = os.environ.get("QT273_VERIFIED_WIDGETS")
    if not expected or not module or os.path.realpath(module) != os.path.realpath(expected):
        emit("BINARY_GATE", "unverified")
        return
    entry = int(gdb.parse_and_eval("(void *) &'QWidget::style() const'"))
    offset = pc - entry
    emit("STYLE_OFFSET", offset)
    if offset != 0x11:
        emit("INSTRUCTION_GATE", "unmatched")
        return
    # The verified wheel's instructions at entry load [rdi+8] and then [rax+0x78].
    newer = frame.newer()
    if newer is not None and newer.type() != gdb.SIGTRAMP_FRAME:
        emit("REGISTER_GATE", "unverified_unwind")
        return
    emit("REGISTER_GATE", "top_or_signal_context")
    inferior = gdb.selected_inferior()
    widget = int(frame.read_register("rdi"))
    register_style_data = int(frame.read_register("rax"))
    vtable = pointer(inferior, widget)
    private = pointer(inferior, widget + 8)
    style_data = pointer(inferior, private + 0x78) if private else None
    emit("WIDGET_READABLE", vtable is not None and private is not None)
    emit("PRIVATE_LINK_READABLE", style_data is not None)
    emit("STYLE_DATA_LINK_MATCH", style_data is not None and style_data == register_style_data)
    emit("FAULT_OPERAND_READABLE", pointer(inferior, register_style_data + 0x20) is not None)
    if vtable:
        try:
            symbol = gdb.execute("info symbol 0x%x" % vtable, to_string=True)
            # Emit only a restricted C++ class identifier, never raw words or addresses.
            match = re.match(r"vtable for ([A-Za-z_][A-Za-z0-9_:]{0,100}) \+", symbol)
            if match and gdb.solib_name(vtable):
                emit("VTABLE_CLASS", match.group(1))
            else:
                emit("VTABLE_CLASS", "unresolved")
        except gdb.error:
            emit("VTABLE_CLASS", "unresolved")
    expected_file = os.environ.get("QT273_CALIBRATION_POINTER")
    if expected_file:
        with open(expected_file, encoding="ascii") as source:
            emit("EXPECTED_WIDGET_MATCH", widget == int(source.read().strip()))
    try:
        fault = int(gdb.parse_and_eval("$_siginfo._sifields._sigfault.si_addr"))
        emit("SIGFAULT_MATCH", fault == register_style_data + 0x20)
    except gdb.error:
        emit("SIGFAULT_MATCH", "unavailable")
    emit("INSPECTION_COMPLETE", True)

try:
    inspect()
except Exception as error:
    emit("INSPECTION_ERROR", type(error).__name__)
end
