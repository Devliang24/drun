"""Exercise Drun against an ephemeral local HTTP service. No account required."""
from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread

HERE = Path(__file__).resolve().parent


class Service(BaseHTTPRequestHandler):
    polls = 0

    def log_message(self, *args):
        pass

    def reply(self, content, mime="application/json"):
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.end_headers()
        self.wfile.write(content.encode())

    def do_GET(self):
        if self.path == "/health":
            self.reply('{"state":"ready"}')
        elif self.path == "/latest":
            self.reply('{"id":"42"}')
        elif self.path == "/jobs/42":
            Service.polls += 1
            self.reply('{"state":"pending"}' if Service.polls == 1 else '{"state":"done"}')
        else:
            self.send_error(404)

    def do_POST(self):
        if self.path != "/v1/chat/completions":
            return self.send_error(404)
        self.rfile.read(int(self.headers["Content-Length"]))
        self.reply('data: {"choices":[{"delta":{"content":"Hi"}}]}\n\ndata: [DONE]\n\n',
                   "text/event-stream")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, help="Save the HTML results in a new file")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp, HTTPServer(("127.0.0.1", 0), Service) as server:
        root = Path(tmp)
        env = dict(os.environ, BASE_URL=f"http://127.0.0.1:{server.server_port}",
                   NO_PROXY="127.0.0.1", no_proxy="127.0.0.1")
        (root / ".env").write_text("BASE_URL=" + env["BASE_URL"])
        cases = root / "tcases"
        cases.mkdir()
        for path in HERE.glob("tc_*.yaml"):
            (cases / path.name).write_bytes(path.read_bytes())

        def cli(*params, failure=False):
            result = subprocess.run(
                [sys.executable, "-m", "drun.cli", *params, "--json"],
                cwd=root, env=env, capture_output=True, text=True, timeout=30)
            if (result.returncode != 0) != failure:
                raise RuntimeError(result.stdout[:1800] + result.stderr[:500])
            return json.loads(result.stdout)["data"]

        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            cli("c", "tcases")
            plan = cli("r", "tcases", "-dry-run", "-secrets", "mask")
            print("Preview:", plan["plan"]["case_instances_count"], "cases")
            health = cases / "tc_health.yaml"
            original = health.read_text()
            health.write_text(original.replace("state, ready", "state, unavailable"))
            failed = cli("r", str(health), "--all", "-secrets", "mask", failure=True)
            step = failed["cases"][0]["steps"][0]
            print("Intentional mismatch:", Path(step["source_file"]).name, "line", step["source_line"])
            health.write_text(original)
            data = cli("r", "tcases", "--all", "-secrets", "mask", "-html", "result.html")
            count = data["summary"]["passed"]
            if count != 3 or Service.polls != 2:
                raise RuntimeError("Unexpected case or polling count")
            print(f"Repaired and rerun: {count} passed (health, polling, chat stream)")
            if args.report:
                with args.report.open("xb") as output:
                    output.write((root / "result.html").read_bytes())
                print("Report:", args.report)
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    main()
