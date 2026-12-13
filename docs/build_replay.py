"""Put recorded_run/events.jsonl inside docs/replay.html, so the page plays the real run with no server and no key.

    python docs/build_replay.py
"""
import json, os

HERE = os.path.dirname(os.path.abspath(__file__))
events = [json.loads(l) for l in open(os.path.join(HERE, "..", "recorded_run", "events.jsonl"), encoding="utf-8") if l.strip()]
page = os.path.join(HERE, "replay.html")
html = open(page, encoding="utf-8").read()
head, rest = html.split('<script id="run-data" type="application/json">', 1)
_, tail = rest.split("</script>", 1)
data = json.dumps(events, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
with open(page, "w", encoding="utf-8", newline="\n") as f:
    f.write(head + '<script id="run-data" type="application/json">' + data + "</script>" + tail)
print("replay.html now holds %d events (%.1f s run)" % (len(events), events[-1]["t"]))
