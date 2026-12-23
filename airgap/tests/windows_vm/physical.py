"""Classify only the practice window's queued input. Keep no key codes or text."""

KEY_DOWN, KEY_UP, CHAR = 0x100, 0x101, 0x102
LEFT_DOWN, LEFT_UP, LEFT_DOUBLE, WHEEL = 0x201, 0x202, 0x203, 0x20A
TAB, PACKET = 9, 0xE7


def classify(message, wp, lp, modified):
    """Return an event category, or None for messages outside this input audit."""
    if KEY_DOWN <= message <= 0x109:  # includes system, dead and Unicode characters
        if modified:
            return "modified"
        if lp & 0xFFFF != 1:
            return "repeat"
        if message in (KEY_DOWN, KEY_UP):
            if message == KEY_DOWN and lp & (1 << 30):
                return "repeat"
            # VK_PACKET can carry a UTF-16 code unit above the virtual key.
            key = {TAB: "tab", PACKET: "packet"}.get(wp & 0xFFFF)
            if key:
                return key + ("_down" if message == KEY_DOWN else "_up")
        if message == CHAR and 0x20 <= wp <= 0xFFFF and not 0x7F <= wp <= 0x9F:
            return "char"
        return "other_key"
    if LEFT_DOWN <= message <= 0x20E:  # all buttons, horizontal and vertical wheel
        if message == LEFT_DOUBLE:
            return "double"
        if modified or (wp & 0xFFFF) != (1 if message == LEFT_DOWN else 0):
            return "modified"
        if message == WHEEL:
            # Nova sends a single ±360 wheel message. A native EDIT can
            # produce several line-change notifications for this one event.
            delta = (wp >> 16) & 0xFFFF
            return {360: "wheel_up", (-360 & 0xFFFF): "wheel_down"}.get(delta, "other_wheel")
        return {LEFT_DOWN: "left_down", LEFT_UP: "left_up"}.get(message, "other_mouse")
    if 0xA1 <= message <= 0xAD or 0x300 <= message <= 0x304:
        return "other_input"  # non-client button, cut, copy, paste, clear or undo
    return None


def validate(events, kind, value=None, *, final=False):
    """Validate one action's input prefix in addition to its visible effects."""
    prior = None
    for row in events:
        if (
            not isinstance(row, dict)
            or set(row) != {"n", "kind", "target"}
            or type(row["n"]) is not int
            or row["n"] <= 0
            or (prior is not None and row["n"] != prior + 1)
        ):
            raise RuntimeError("Invalid or missing practice input record.")
        prior = row["n"]
    if kind in ("first", "second"):
        if not isinstance(value, str) or not value:
            raise RuntimeError("Expected a nonempty test draft.")
        units = len(value.encode("utf-16-le")) // 2
        downs = ups = chars = 0
        for row in events:
            # TranslateMessage posts WM_CHAR. The corresponding key release
            # can be dequeued on either side of that generated message.
            if row["target"] != kind:
                raise RuntimeError("Input went to the wrong editor.")
            key = row["kind"]
            if key == "packet_down" and downs == ups and downs < units:
                downs += 1
            elif key == "packet_up" and ups < downs:
                ups += 1
            elif key == "char" and chars < downs:
                chars += 1
            else:
                raise RuntimeError("Unexpected key, character or repetition during typing.")
        complete = downs == ups == chars == units
    else:
        if kind == "none":
            expected = []
        elif kind == "scroll" and value in ("up", "down"):
            expected = [("wheel_" + value, ("scroll",))]
        elif kind == "tab":
            # The fixture moves focus on key down. Release can already be
            # queued against the original child or delivered to its successor.
            expected = [("tab_down", ("first",)), ("tab_up", ("first", "second"))]
        elif kind in ("save", "new_chat"):
            expected = [("left_down", (kind,)), ("left_up", (kind,))]
        else:
            raise RuntimeError("Unknown practice input expectation.")
        for index, row in enumerate(events):
            if index >= len(expected):
                raise RuntimeError("Unexpected extra input in the practice window.")
            action, targets = expected[index]
            if row["kind"] != action or row["target"] not in targets:
                raise RuntimeError("Wrong input or target in the practice window.")
        complete = len(events) == len(expected)
    if final and not complete:
        raise RuntimeError("Missing practice input.")
    return complete
