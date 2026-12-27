"""python inference_server.py av://PROJECT@REF/model.safetensors [PORT]

Loads the weights of one pinned version, tensor by tensor, and serves their names, shapes and checksums at /. Replace the
dictionary with your model's `load_state_dict`; the address printed at start names the exact commit that is being served."""
from __future__ import annotations

import hashlib
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import av_driver


def load(url: str) -> dict:
    with av_driver.Driver.open() as driver, driver.address(url) as found:
        model = found.version.tensors(found.path)
        weights = {name: {"dtype": info.dtype, "shape": list(info.shape),
                          "sha256": hashlib.sha256(model.get_tensor(name)).hexdigest()} for name, info in model.tensors.items()}
        return {"version": found.pinned, "tensors": weights}


def serve(state: dict, port: int = 8765) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body = json.dumps(state).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: object) -> None:
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    loaded = load(sys.argv[1])
    print(f"serving {loaded['version']}")
    serve(loaded, *map(int, sys.argv[2:3])).serve_forever()
