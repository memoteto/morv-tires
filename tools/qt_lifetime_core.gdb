set pagination off
python
import gdb
import struct

frame = gdb.newest_frame()
while frame is not None:
    if "QWidget::style()" in (frame.name() or ""):
        try:
            frame.select()
            print("FAULT_STYLE_FRAME", frame.name(), gdb.solib_name(frame.pc()))
            gdb.execute("info registers")
            gdb.execute("x/16i $pc-16")
        except gdb.error as error:
            print("FRAME_INSPECTION_UNAVAILABLE", error)
    frame = frame.older()

try:
    cap = 262144
    count = int(gdb.parse_and_eval("morv_next"))
    address = int(gdb.parse_and_eval("&morv_ring"))
    data = bytes(gdb.selected_inferior().read_memory(address, cap * 32))
    entries = []
    for seq in range(max(0, count - cap), count):
        event = struct.unpack_from("=QQQQ", data, (seq % cap) * 32)
        if event[0] == seq:
            entries.append(event)
    names = {1: "QSS_BEGIN", 2: "QSS_END", 3: "STYLE_IN", 4: "STYLE_OUT",
             5: "D0_IN", 6: "D0_OUT", 7: "D1_IN", 8: "D1_OUT",
             9: "D2_IN", 10: "D2_OUT"}
    print("NATIVE_PROBE_COUNTS", count, int(gdb.parse_and_eval("morv_styles")),
          int(gdb.parse_and_eval("morv_qss")), int(gdb.parse_and_eval("morv_dtor")))
    def show(prefix, event):
        seq, kind, obj, caller = event
        where = gdb.execute("info symbol 0x%x" % caller, to_string=True).strip() if caller else ""
        print(prefix, seq, names.get(kind, kind), hex(obj), hex(caller), where)
    for event in entries[-32:]:
        show("PROBE_TAIL", event)
    last_style = next((e for e in reversed(entries) if e[1] == 3), None)
    if last_style:
        start = next((e[0] for e in reversed(entries)
                      if e[1] == 1 and e[0] < last_style[0]), None)
        print("LAST_STYLE_CANDIDATE", hex(last_style[2]), "qss_start", start)
        matches = [e for e in entries if e[2] == last_style[2] and e[1] in range(5, 11)]
        for event in matches[-24:]:
            show("SAME_ADDRESS_DESTRUCTION", event)
        print("SAME_ADDRESS_DESTRUCTION_COUNT", len(matches))
except (gdb.error, ValueError, OSError) as error:
    print("NATIVE_TRACE_NOT_AVAILABLE", error)
end
