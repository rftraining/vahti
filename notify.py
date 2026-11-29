"""Push notification through ntfy (https://ntfy.sh or a self-hosted server)."""

import urllib.error
import urllib.request

PRIORITY = {"OK": "2", "WARNING": "4", "CRITICAL": "5", "UNKNOWN": "3"}
TAGS = {"OK": "white_check_mark", "WARNING": "warning", "CRITICAL": "rotating_light",
        "UNKNOWN": "grey_question"}


def send(cfg, hostname, status, report):
    """Returns (sent, detail). Never raises: a failed push must not fail the run."""
    topic = cfg.get("notify", "ntfy_topic").strip()
    if not topic:
        return False, "no ntfy topic configured"
    url = cfg.get("notify", "ntfy_url").rstrip("/") + "/" + topic
    title = f"Vahti {hostname}: {status}".encode("ascii", "replace").decode("ascii")
    req = urllib.request.Request(
        url,
        data=report[:3500].encode("utf-8"),
        headers={"Title": title, "Priority": PRIORITY[status], "Tags": TAGS[status]},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return True, f"HTTP {resp.status}"
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return False, str(exc)
