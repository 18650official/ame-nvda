import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addon" / "globalPlugins" / "aleAI"))
import actions

events = []
actions._mouse = lambda dx, dy, flags, data=0: events.append(("mouse", flags))
actions._key_event = lambda vk, flags=0: events.append(("key", vk))
actions._HELD_KEYS.clear()
actions._HELD_KEYS.update({0x41, 0x10})
actions._HELD_MOUSE.clear()
actions._HELD_MOUSE.add("left")
released = actions.release_all_input()
mouse_flags = [value for kind, value in events if kind == "mouse"]
key_codes = [value for kind, value in events if kind == "key"]
assert actions.MOUSEEVENTF_LEFTUP in mouse_flags
# 只释放自己按下过的键，不能补发右键/中键抬起（否则会弹出右键菜单）
assert actions.MOUSEEVENTF_RIGHTUP not in mouse_flags
assert actions.MOUSEEVENTF_MIDDLEUP not in mouse_flags
assert 0x41 in key_codes and 0x10 in key_codes
assert "mouse:left" in released and "key:65" in released
assert not actions._HELD_KEYS
assert not actions._HELD_MOUSE
print("input release OK", released)
