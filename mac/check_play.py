"""How did GlassMacro do in the pretend Rivals? Reads the log pretend_rivals.py
wrote.   python mac/check_play.py pretend.txt [loadouts it should have picked] [mac-test-log.txt]"""
import json
import sys

log = [json.loads(line) for line in open(sys.argv[1], encoding="utf-8") if line.strip()]
want = int(sys.argv[2]) if len(sys.argv) > 2 else 3
fails = 0


def check(ok, what):
    global fails
    fails += not ok
    print(("PASS  " if ok else "FAIL  ") + what)


sizes = [(e["w"], e["h"]) for e in log if e["kind"] == "size"]
screen = next((tuple(e["screen"]) for e in log if e["kind"] == "size"), (0, 0))
rounds, now = [], None
for e in log:
    if e["kind"] == "picker":
        now = {"open": e["t"], "hits": [], "end": None}
        rounds.append(now)
    elif e["kind"] == "click" and now and now["end"] is None and e["hit"] != "game":
        now["hits"].append(e["hit"])
        if isinstance(e["hit"], dict) and e["hit"]["done"]:
            now["end"] = e["t"]
done = [r for r in rounds if r["end"]]
for i, r in enumerate(rounds, 1):
    names = [h["tile"] if isinstance(h, dict) else h for h in r["hits"]]
    print(f"      picker {i}: {', '.join(names) or 'no clicks'}"
          + (f"  ({r['end'] - r['open']:.1f} s after it opened)" if r["end"] else "  (not finished)"))
offs = [max(map(abs, h["off"])) for r in rounds for h in r["hits"] if isinstance(h, dict)]
keys = {}
for e in log:
    if e["kind"] == "key":
        keys[e["key"]] = keys.get(e["key"], 0) + 1
shots = sum(e["kind"] == "click" and e["hit"] == "game" for e in log)
check(bool(sizes) and screen[0] > 0 and sizes[-1][0] >= screen[0] - 1 and sizes[-1][1] >= screen[1] - 90,
      f"Roblox's window was made full screen: {sizes[0] if sizes else None} -> {sizes[-1] if sizes else None}, "
      f"screen {screen}")
check(len(done) >= want, f"whole loadouts picked: {len(done)} of {len(rounds)} pickers (want {want})")
first = [r["hits"][0]["tile"] if r["hits"] and isinstance(r["hits"][0], dict) else "-" for r in done]
check(bool(done) and all(f == "Grenade Launcher" for f in first), f"Grenade Launcher first, every time: {first}")
check(bool(done) and all([h["tile"] for h in r["hits"][1:]] == ["Random"] * 3 for r in done
                         if all(isinstance(h, dict) for h in r["hits"])), "then Random three times")
check(bool(offs) and max(offs) <= 20, f"clicks land in the middle of the tile: at most {max(offs or [999]):.0f} px off")
check(keys.get("space", 0) >= 2, f"it jumps between pickers: {keys}")
check(shots >= 1, f"it shoots between pickers: {shots} clicks")
drawn = sorted(e["secs"] for e in log if e["kind"] == "drawn")
if drawn:
    print(f"      (the pretend game itself takes {drawn[len(drawn) // 2]:.2f} s to draw a tab)")
later = [r["end"] - r["open"] for r in done[1:]]        # the first one also learns the picker
limit = 8 if screen[1] >= 1080 else 12          # GitHub's Mac has no real graphics chip: slow on the Retina screen
check(bool(later) and max(later) <= limit, f"it picks right away: {', '.join(f'{t:.1f} s' for t in later) or 'never'}")
if len(sys.argv) > 3:
    steps = [ln.split("INPUT CHECK ")[1].strip() for ln in open(sys.argv[3], encoding="utf-8") if "-> " in ln
             and "INPUT CHECK " in ln]
    check(len(steps) == 4 and all("REACTED" in t for t in steps), f"the game feels keys and mouse: {steps}")
print("ALL GOOD" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
