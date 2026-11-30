"""Configuration loading. Plain INI file, standard library only."""

import configparser
import os

DEFAULT_PATH = "/etc/vahti/vahti.conf"

DEFAULTS = {
    "llm": {
        "host": "http://127.0.0.1:11434",
        "model": "qwen2.5:3b",
        "num_ctx": "4096",
        "timeout": "900",
        "num_thread": "0",
    },
    "agent": {
        "max_steps": "6",
        "disk_warn_percent": "85",
    },
    "notify": {
        "ntfy_url": "https://ntfy.sh",
        "ntfy_topic": "",
    },
    "paths": {
        "state_dir": "/var/lib/vahti",
    },
}


def load(path=None):
    """Return a ConfigParser filled with defaults, then the config file."""
    cfg = configparser.ConfigParser()
    cfg.read_dict(DEFAULTS)
    path = path or os.environ.get("VAHTI_CONFIG") or DEFAULT_PATH
    if os.path.exists(path):
        cfg.read(path)
    # Environment overrides are handy for testing against a mock server.
    if os.environ.get("VAHTI_LLM_HOST"):
        cfg["llm"]["host"] = os.environ["VAHTI_LLM_HOST"]
    if os.environ.get("VAHTI_MODEL"):
        cfg["llm"]["model"] = os.environ["VAHTI_MODEL"]
    if os.environ.get("VAHTI_NUM_THREAD"):
        cfg["llm"]["num_thread"] = os.environ["VAHTI_NUM_THREAD"]
    if os.environ.get("VAHTI_STATE_DIR"):
        cfg["paths"]["state_dir"] = os.environ["VAHTI_STATE_DIR"]
    return cfg
