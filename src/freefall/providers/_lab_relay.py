"""Generic SSH relay to a loopback OpenAI-compatible inference server."""
import http.client
import json
import sys

data = json.load(sys.stdin)
if not data.get("stream"):
    sys.exit(2)
port = data.pop("_freefall_relay_port", 8000)
if type(port) is not int or not 1 <= port <= 65535:
    sys.exit(2)
conn = http.client.HTTPConnection("127.0.0.1", port, timeout=100)
conn.request("POST", "/v1/chat/completions", json.dumps(data, allow_nan=False).encode(),
             {"Content-Type": "application/json", "Accept": "text/event-stream"})
response = conn.getresponse()
if response.status != 200:
    print(json.dumps({"relay_http_status": response.status}), flush=True)
    sys.exit(3)
for raw in response:
    if not raw.startswith(b"data:"):
        continue
    event = raw[5:].strip()
    if event == b"[DONE]":
        break
    row = json.loads(event)
    if "error" in row:
        sys.exit(4)
    for choice in row.get("choices", []):
        piece = (choice.get("delta") or {}).get("content")
        if piece:
            print(json.dumps(piece), flush=True)
conn.close()
