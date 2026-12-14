"""
Single-process entry point for hosting on Streamlit Community Cloud.

Starts the FastAPI backend in a background thread, listening on localhost only,
then renders the same UI as ui/app.py. Vector search runs in-process, SQLite
holds the data and Redis is not used.

Local development and Docker do not use this file: they run the API and
ui/app.py as separate processes.

    streamlit run streamlit_app.py
"""
from __future__ import annotations

import os
import runpy
import sys
import threading
import time
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parent
STARTUP_TIMEOUT_SECONDS = 600  # the first start downloads the embedding model


def _load_secrets() -> None:
    """Expose Streamlit secrets as environment variables, which the settings read."""
    try:
        for key, value in st.secrets.items():
            if isinstance(value, (str, int, float, bool)):
                os.environ[key] = str(value).strip()
    except FileNotFoundError:
        pass  # no secrets file: rely on the environment


@st.cache_resource(show_spinner="Starting the support system. The first start takes a few minutes.")
def _start_backend(port: int) -> None:
    """Run the API once per server process, shared by every visitor."""
    import uvicorn

    from api.main import app

    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
    while not server.started:
        if not thread.is_alive() or time.monotonic() > deadline:
            raise RuntimeError("The API did not start. Check the app logs.")
        time.sleep(0.5)


os.chdir(ROOT)  # the database and vector store paths are relative
sys.path.insert(0, str(ROOT))
_load_secrets()

port = int(os.environ.setdefault("EMBEDDED_API_PORT", "8080"))
os.environ.setdefault("API_BASE", f"http://127.0.0.1:{port}/api/v1")
os.environ.setdefault("HOSTED_DEMO", "1")  # shows the public demo notice
os.environ.setdefault("CHROMA_PORT", "1")  # no Chroma server: use the on-disk client
(ROOT / "data").mkdir(exist_ok=True)

_start_backend(port)
runpy.run_path(str(ROOT / "ui" / "app.py"), run_name="__main__")
