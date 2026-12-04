"""Send one probe command and print its result: cmd.py '<json>' [timeout_s]"""

import json
import sys
import time
import urllib.error
import urllib.request

S = "http://127.0.0.1:8021"


def call(cmd: dict, timeout: float = 30) -> dict:
    req = urllib.request.Request(
        S + "/enqueue", data=json.dumps(cmd).encode(), headers={"content-type": "application/json"}
    )
    cid = json.load(urllib.request.urlopen(req))["id"]
    end = time.time() + timeout
    while time.time() < end:
        try:
            return json.load(urllib.request.urlopen(f"{S}/result?id={cid}"))
        except urllib.error.HTTPError:
            time.sleep(0.4)
    return {"id": cid, "timeout": True}


if __name__ == "__main__":
    if sys.argv[1] == "clients":
        print(json.dumps(json.load(urllib.request.urlopen(S + "/clients")), ensure_ascii=False, indent=1))
        sys.exit()
    out = call(json.loads(sys.argv[1]), float(sys.argv[2]) if len(sys.argv) > 2 else 30)
    print(json.dumps(out, ensure_ascii=False, indent=1))
