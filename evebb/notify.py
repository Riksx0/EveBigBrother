"""Envio de alertas a Discord con cooldown y limite de tasa."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from io import BytesIO
from queue import Empty, Queue

import requests

log = logging.getLogger(__name__)


@dataclass(slots=True)
class Alert:
    device: str
    watch: str
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    image: bytes | None = None


class Notifier(threading.Thread):
    def __init__(
        self,
        webhook: str,
        queue: Queue[Alert],
        stop: threading.Event,
        min_interval: float = 2.0,
        cooldown: float = 45.0,
    ) -> None:
        super().__init__(name="notifier", daemon=True)
        self.webhook = webhook
        self.queue = queue
        self.stop = stop
        self.min_interval = min_interval
        self.cooldown = cooldown
        self._last_global = 0.0
        self._last_key: dict[tuple[str, str], float] = {}
        self.sent = 0

    def run(self) -> None:
        while not self.stop.is_set():
            try:
                alert = self.queue.get(timeout=0.2)
            except Empty:
                continue
            self._handle(alert)

    def _handle(self, alert: Alert) -> None:
        key = (alert.device, alert.watch)
        now = time.monotonic()

        if now - self._last_key.get(key, 0.0) < self.cooldown:
            log.debug("cooldown activo para %s/%s, alerta descartada", alert.device, alert.watch)
            return

        wait = self.min_interval - (now - self._last_global)
        if wait > 0:
            self.stop.wait(wait)

        if self._post(alert):
            self._last_key[key] = time.monotonic()
            self._last_global = time.monotonic()
            self.sent += 1

    def _post(self, alert: Alert) -> bool:
        if not self.webhook:
            log.error("sin webhook configurado; alerta perdida: %s", alert.added)
            return False

        lines = [f"**{alert.device}** · {alert.watch}"]
        if alert.added:
            lines.append("nuevo: " + ", ".join(alert.added[:8]))
        if alert.removed:
            lines.append("fuera: " + ", ".join(alert.removed[:8]))

        files = None
        if alert.image:
            files = {"file": ("panel.png", BytesIO(alert.image))}

        for attempt in (0, 1):
            try:
                response = requests.post(
                    self.webhook,
                    data={"content": "\n".join(lines)},
                    files=files,
                    timeout=10,
                )
            except requests.RequestException as exc:
                log.error("fallo de red al enviar a Discord: %s", exc)
                return False

            if response.status_code in (200, 204):
                log.info("alerta enviada: %s/%s", alert.device, alert.watch)
                return True

            if response.status_code == 429 and attempt == 0:
                retry = float(response.json().get("retry_after", 1.0))
                log.warning("rate limit de Discord, reintentando en %.1fs", retry)
                self.stop.wait(min(retry, 5.0))
                if files:
                    files = {"file": ("panel.png", BytesIO(alert.image or b""))}
                continue

            log.error("Discord %s: %s", response.status_code, response.text[:200])
            return False

        return False
