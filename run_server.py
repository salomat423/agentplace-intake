"""Local runner (Windows scheduled task): reads .env, serves on 127.0.0.1:8720, logs to logs/server.log.
Tailscale Funnel publishes it on https://<machine>.ts.net:8443."""
import logging
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)
for line in open(os.path.join(HERE, ".env"), encoding="utf-8").read().splitlines():
    if "=" in line and not line.lstrip().startswith("#"):
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())
os.environ.setdefault("INTAKE_DB", os.path.join(HERE, "data", "intake.db"))
os.makedirs(os.path.join(HERE, "data"), exist_ok=True)
os.makedirs(os.path.join(HERE, "logs"), exist_ok=True)
log_file = open(os.path.join(HERE, "logs", "server.log"), "a", encoding="utf-8", buffering=1)
sys.stdout = sys.stderr = log_file  # pythonw has no console
logging.basicConfig(stream=log_file, level=logging.INFO, format="%(message)s", force=True)

import uvicorn  # noqa: E402

uvicorn.run("app.main:app", host="127.0.0.1", port=int(os.environ.get("PORT", "8720")),
            proxy_headers=True, log_config=None)
