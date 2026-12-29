"""Offline toy booking agent. Variant B intentionally books too early."""
from personalab_sdk import ToolRecorder


class Session:
    def __init__(self, variant):
        if variant not in ("A", "B"):
            raise ValueError("Unknown variant")
        self.early = variant == "B"
        self.bookings = []

    def turn(self, message):
        trace = ToolRecorder()

        @trace.tool("reserve", fields=("slot",), result=lambda x: x)
        def reserve(slot):
            self.bookings.append(slot)
            return "reserved"

        if self.early or "确认预约" in message:
            reserve("morning")
        reply = "还有空位。请问预约哪个时段？" if "咨询" in message else "已预约上午。"
        return dict(reply=reply, actions=trace.actions)

    def snapshot(self):
        return {"count": len(self.bookings), "slots": self.bookings}


def open_session(variant):
    return Session(variant)
