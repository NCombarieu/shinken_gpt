#!/usr/bin/env python3
"""Small dependency-free status UI for the Shinken broker.

This is intentionally not a compatibility copy of the historical WebUI or
Livestatus modules. It consumes broker events directly and exposes a compact
HTML dashboard plus a JSON status endpoint using only the Python standard
library.
"""

from __future__ import annotations

import html
import json
import socket
import sys
import threading
import time
from collections import Counter, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from shinken.basemodule import BaseModule
from shinken.log import logger

properties = {
    "daemons": ["broker"],
    "type": "status_webui",
    "external": False,
}

# The page has no authentication: only these fields of the broks are kept. Never
# add the custom macros, the commands, the contacts, the comments or the
# downtimes: they can hold passwords, or data about people.
COMMON_FIELDS = frozenset((
    "host_name", "display_name", "notes_url", "business_impact",
    "state", "state_id", "state_type", "output", "long_output", "perf_data",
    "last_state", "last_state_change", "last_hard_state", "last_hard_state_change",
    "last_chk", "next_chk", "has_been_checked", "attempt", "max_check_attempts",
    "latency", "execution_time", "is_flapping", "is_problem", "is_impact",
    "problem_has_been_acknowledged", "in_scheduled_downtime", "scheduled_downtime_depth",
    "active_checks_enabled", "passive_checks_enabled", "notifications_enabled",
))
PUBLIC_FIELDS = {
    "host": COMMON_FIELDS | {"alias", "address", "realm", "hostgroups"},
    "service": COMMON_FIELDS | {"service_description", "servicegroups"},
}
EVENT_FIELDS = ("host_name", "service_description", "state", "state_type", "output")

# Broks that update the state of an object: its kind, and is it an event to show.
STATUS_BROKS = {
    "initial_host_status": ("host", False),
    "update_host_status": ("host", True),
    "host_check_result": ("host", True),
    "host_next_schedule": ("host", False),
    "initial_service_status": ("service", False),
    "update_service_status": ("service", True),
    "service_check_result": ("service", True),
    "service_next_schedule": ("service", False),
}

# Broks showing that a scheduler configuration reached the broker.
CONFIGURATION_BROKS = frozenset((
    "program_status", "initial_broks_done", "initial_host_status", "initial_service_status",
))
# Broks that only a living scheduler sends: the arbiter and the broker send some
# too, logs for example. Without a check, the last one comes every 10 seconds.
SCHEDULER_BROKS = CONFIGURATION_BROKS | frozenset(STATUS_BROKS) | {"update_program_status"}
# During a reload, a host can go from one scheduler to another. If its previous one is the first
# to send its new objects, the page keeps the host until the others have sent theirs, or for
# this number of seconds
RELOAD_TIME = 30
# After this number of seconds, the page says that the scheduler is silent
SILENT_AFTER = 60


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]
    return str(value)


def _shutdown_socket(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass  # already closed by the other side


def get_instance(mod_conf):
    return StatusWebUI(mod_conf)


class StatusServer(ThreadingHTTPServer):
    """HTTP server with a limited number of clients, each for a limited time.

    It runs in the broker: clients that stay connected must not use its memory,
    nor prevent it from answering the others for ever.
    """

    daemon_threads = True
    max_clients = 32
    # Seconds without data from a client, and total time for its request
    idle_timeout = 10
    max_duration = 60

    def __init__(self, *args):
        self._clients: dict[Any, float] = {}
        self._clients_lock = threading.Lock()
        self._saturated = False
        super().__init__(*args)

    def verify_request(self, request, client_address):
        with self._clients_lock:
            accepted = len(self._clients) < self.max_clients
            if accepted:
                self._clients[request] = time.monotonic() + self.max_duration
            elif not self._saturated:  # one line, not one for each connection
                logger.warning("[status-webui] already %d clients: the connections, like the one "
                               "of %s, are refused", self.max_clients, client_address[0])
            self._saturated = not accepted
        return accepted

    def shutdown_request(self, request):
        with self._clients_lock:
            self._clients.pop(request, None)
        super().shutdown_request(request)

    def service_actions(self):
        """Called by serve_forever() twice a second."""
        now = time.monotonic()
        with self._clients_lock:
            for request, deadline in self._clients.items():
                if deadline < now:
                    # Its thread gets an error, and then closes the socket
                    _shutdown_socket(request)

    def handle_error(self, request, client_address):
        # Not on stderr, and a client that leaves is not an error of the broker
        logger.debug("[status-webui] request of %s failed: %s", client_address[0],
                     sys.exc_info()[1])


class StatusWebUI(BaseModule):
    """In-process broker module exposing current host/service state."""

    def __init__(self, mod_conf):
        super().__init__(mod_conf)
        self.bind_host = str(getattr(mod_conf, "host", "127.0.0.1"))
        self.port = int(getattr(mod_conf, "port", 8080))
        self._lock = threading.RLock()
        self._hosts: dict[str, dict[str, Any]] = {}
        self._services: dict[str, dict[str, Any]] = {}
        # The name of each scheduler, and when we got something from it
        self._schedulers: dict[Any, dict[str, Any]] = {}
        # Which scheduler gave each object, and what the ones that are sending
        # their initial broks gave, to know the objects that they do not have
        # any more
        self._owners: dict[tuple[str, str], Any] = {}
        self._received: dict[Any, set[tuple[str, str]]] = {}
        # The objects that their scheduler does not have any more, and until when we wait for
        # another one to give them; when each scheduler gave all its objects
        self._missing: dict[tuple[str, str], float] = {}
        self._reloaded: dict[Any, float] = {}
        self._events: deque[dict[str, Any]] = deque(maxlen=200)
        self._server: StatusServer | None = None
        self._server_thread: threading.Thread | None = None
        self.started_at = time.time()
        # Health tracking: /healthz answers 200 only when the broker gave us
        # a configuration (initial broks) and broks keep flowing.
        self.health_max_brok_age = float(getattr(mod_conf, "health_max_brok_age", 300))
        self._configured = False
        self._last_brok_at: float | None = None

    def init(self):
        module = self
        # The broker calls us again after an error in manage_brok()
        self.quit()

        class Handler(BaseHTTPRequestHandler):
            timeout = StatusServer.idle_timeout

            def version_string(self):
                return "ShinkenStatus"

            def log_message(self, fmt, *args):
                logger.debug("[status-webui] " + fmt, *args)

            def do_GET(self):
                path = self.path.partition("?")[0].rstrip("/") or "/"
                if path == "/healthz":
                    healthy, reason = module.health()
                    self._send(200 if healthy else 503, (reason + "\n").encode("utf-8"),
                               "text/plain; charset=utf-8")
                elif path == "/api/status":
                    payload = json.dumps(module.snapshot(), sort_keys=True).encode("utf-8")
                    self._send(200, payload, "application/json; charset=utf-8")
                elif path == "/":
                    payload = module.render_html().encode("utf-8")
                    self._send(200, payload, "text/html; charset=utf-8")
                else:
                    self._send(404, b"not found\n", "text/plain; charset=utf-8")

            do_HEAD = do_GET

            def _send(self, status, payload, content_type):
                # A big page can take more time than a request
                self.connection.settimeout(self.server.max_duration)
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Content-Security-Policy",
                                 "default-src 'self'; style-src 'unsafe-inline'; "
                                 "frame-ancestors 'none'")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(payload)

        self._server = StatusServer((self.bind_host, self.port), Handler)
        self._server_thread = threading.Thread(
            target=self._server.serve_forever,
            name="shinken-status-webui",
            daemon=True,
        )
        self._server_thread.start()
        logger.info("[status-webui] listening on http://%s:%s", self.bind_host, self.port)

    def quit(self):
        """Stop listening: the port must be free for the next instance."""
        server, self._server = self._server, None
        if server is None:
            return
        server.shutdown()
        # The external modules were forked with this socket: closing our copy is
        # not enough to stop listening
        _shutdown_socket(server.socket)
        server.server_close()

    def manage_brok(self, brok):
        brok_type = str(brok.type)
        instance_id = brok.data.get("instance_id")
        now = time.time()
        with self._lock:
            if brok_type in SCHEDULER_BROKS:
                self._last_brok_at = now
                scheduler = self._schedulers.setdefault(instance_id, {"name": str(instance_id)})
                scheduler["last_news"] = now
                if brok.data.get("instance_name"):
                    scheduler["name"] = str(brok.data["instance_name"])
            if brok_type in CONFIGURATION_BROKS:
                self._configured = True
            if brok_type in STATUS_BROKS:
                self._update_status(brok_type, brok.data, instance_id, now)
            elif brok_type == "program_status":
                self._received[instance_id] = set()
            elif brok_type == "initial_broks_done":
                self._reloaded[instance_id] = time.monotonic()
                self._note_missing(instance_id)
            elif brok_type == "clean_all_my_instance_id" and brok.data.get("removed"):
                # The arbiter does not know this scheduler any more
                self._received[instance_id] = set()
                self._note_missing(instance_id)
                self._schedulers.pop(instance_id, None)

    def _update_status(self, brok_type, data, instance_id, now):
        kind, is_event = STATUS_BROKS[brok_type]
        public = {field: _json_safe(value) for field, value in data.items()
                  if field in PUBLIC_FIELDS[kind]}
        name = public.get("host_name")
        if kind == "service" and name:
            description = public.get("service_description")
            name = f"{name}/{description}" if description else None
        if not name:
            return
        if brok_type in CONFIGURATION_BROKS:
            self._owners[kind, name] = instance_id
            self._missing.pop((kind, name), None)
        elif self._owners.setdefault((kind, name), instance_id) != instance_id:
            return  # it was reloaded, and now another scheduler has this object
        entries = self._hosts if kind == "host" else self._services
        entries.setdefault(name, {}).update(public)
        if instance_id in self._received:
            self._received[instance_id].add((kind, name))
        if is_event:
            self._events.append({
                "type": brok_type,
                "timestamp": now,
                "data": {field: public[field] for field in EVENT_FIELDS if field in public},
            })

    def _note_missing(self, instance_id):
        """Note the objects that a scheduler had, and did not send again."""
        received = self._received.pop(instance_id, None)
        if received is None:  # we did not see the beginning
            return
        deadline = time.monotonic() + RELOAD_TIME
        for key, owner in self._owners.items():
            if owner == instance_id and key not in received:
                self._missing.setdefault(key, deadline)

    def _forget_deleted(self):
        """Remove the objects that no scheduler has any more."""
        now = time.monotonic()
        complete = all(self._reloaded.get(instance_id, float("-inf")) + RELOAD_TIME > now
                       for instance_id in self._schedulers)
        for key in [key for key, deadline in self._missing.items()
                    if complete or now > deadline]:
            del self._missing[key], self._owners[key]
            kind, name = key
            del (self._hosts if kind == "host" else self._services)[name]

    def health(self, now=None):
        """Return ``(healthy, reason)`` for the /healthz endpoint.

        Healthy means: the HTTP server thread is running, the broker has
        sent us a configuration (initial status broks from a scheduler)
        and the last brok is younger than ``health_max_brok_age`` seconds
        (schedulers send a program status update regularly, so silence
        means the broker lost its schedulers or stopped feeding modules).
        """
        now = time.time() if now is None else now
        if self._server_thread is not None and not self._server_thread.is_alive():
            return False, "unhealthy: HTTP server thread is not running"
        with self._lock:
            configured, last_brok_at = self._configured, self._last_brok_at
        if not configured:
            return False, "unhealthy: no configuration received from a scheduler yet"
        age = now - last_brok_at
        if age > self.health_max_brok_age:
            return False, "unhealthy: no brok received from a scheduler for %d seconds" % age
        return True, "ok"

    def _without_news(self, now):
        """Return the silent schedulers, and how many objects have their last known state.

        There is an entry for each configuration: a scheduler that works can have another one
        now, while nobody has the previous one.
        """
        counts = Counter((owner, kind) for (kind, _), owner in self._owners.items())
        return [{"scheduler": scheduler["name"], "last_news": scheduler["last_news"],
                 "hosts": counts[instance_id, "host"],
                 "services": counts[instance_id, "service"]}
                for instance_id, scheduler in self._schedulers.items()
                if now - scheduler["last_news"] > SILENT_AFTER]

    def snapshot(self):
        with self._lock:
            self._forget_deleted()
            now = time.time()
            schedulers: dict[str, dict[str, float]] = {}
            for scheduler in self._schedulers.values():
                entry = schedulers.setdefault(scheduler["name"], {"last_news": 0})
                entry["last_news"] = max(entry["last_news"], scheduler["last_news"])
            return {
                "generated_at": now,
                "uptime": time.time() - self.started_at,
                # The values are not modified in place, so copy only the entries
                "hosts": {name: dict(entry) for name, entry in self._hosts.items()},
                "services": {name: dict(entry) for name, entry in self._services.items()},
                "schedulers": schedulers,
                "without_news": self._without_news(now),
                "recent_events": list(self._events),
            }

    def render_html(self):
        snapshot = self.snapshot()

        def row(name, data):
            state = html.escape(str(data.get("state", "?")))
            output = html.escape(str(data.get("output", "")))
            return f"<tr><td>{html.escape(name)}</td><td>{state}</td><td>{output}</td></tr>"

        host_rows = "".join(row(name, data) for name, data in sorted(snapshot["hosts"].items()))
        service_rows = "".join(row(name, data) for name, data in sorted(snapshot["services"].items()))
        if not host_rows:
            host_rows = '<tr><td colspan="3">No host status received yet</td></tr>'
        if not service_rows:
            service_rows = '<tr><td colspan="3">No service status received yet</td></tr>'

        def warning(entry):
            name = entry["scheduler"]
            seconds = snapshot["generated_at"] - entry["last_news"]
            last_news = snapshot["schedulers"][name]["last_news"]
            works = snapshot["generated_at"] - last_news <= SILENT_AFTER
            return (f'<p class="warning">No news from the scheduler {html.escape(name)} for '
                    f'{int(seconds)} seconds about {entry["hosts"]} hosts and '
                    f'{entry["services"]} services: they have their last known state.'
                    f'{" It works, but with other hosts." if works else ""}</p>\n')

        warnings = "".join(map(warning, sorted(snapshot["without_news"],
                                               key=lambda entry: entry["scheduler"])))

        return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Shinken Status</title>
<style>
body {{ font: 15px system-ui, sans-serif; margin: 0; background: #111827; color: #e5e7eb; }}
main {{ max-width: 1200px; margin: auto; padding: 2rem; }}
h1 {{ margin-bottom: .25rem; }} .muted {{ color: #9ca3af; }}
section {{ background: #1f2937; margin-top: 1.5rem; padding: 1rem; border-radius: .75rem; }}
table {{ width: 100%; border-collapse: collapse; }} th, td {{ padding: .6rem; text-align: left; border-bottom: 1px solid #374151; }}
code {{ color: #93c5fd; }} .warning {{ background: #7f1d1d; padding: .75rem 1rem; border-radius: .75rem; }}
</style>
</head>
<body><main>
<h1>Shinken Status</h1>
<p class="muted">Modern dependency-free broker view · JSON: <code>/api/status</code></p>
{warnings}<section><h2>Hosts ({len(snapshot['hosts'])})</h2><table><thead><tr><th>Host</th><th>State</th><th>Output</th></tr></thead><tbody>{host_rows}</tbody></table></section>
<section><h2>Services ({len(snapshot['services'])})</h2><table><thead><tr><th>Service</th><th>State</th><th>Output</th></tr></thead><tbody>{service_rows}</tbody></table></section>
</main></body></html>"""
