import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addon" / "globalPlugins" / "aleAI"))
import actions

events = []
actions._mouse = lambda dx, dy, flags, data=0: events.append(flags)
actions._key_event = lambda vk, flags=0: events.append(vk)
actions._HELD_KEYS.clear()
actions._HELD_KEYS.update({0x41, 0x10})
actions._HELD_MOUSE.clear()
actions._HELD_MOUSE.add("left")
released = actions.release_all_input()
assert actions.MOUSEEVENTF_LEFTUP in events
assert actions.MOUSEEVENTF_RIGHTUP in events
assert actions.MOUSEEVENTF_MIDDLEUP in events
assert 0x41 in events and 0x10 in events
assert "mouse:left" in released and "key:65" in released
assert not actions._HELD_KEYS
assert not actions._HELD_MOUSE
print("input release OK", released)
