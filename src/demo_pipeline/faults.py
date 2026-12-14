"""Fault switches: make the pipeline fail on purpose, the way real pipelines fail.

Each fault reproduces a failure seen in a production pipeline, and only its symptoms:
nothing in the logs says that a fault was injected, because the guardian has to find
the cause from the evidence, as it would for a real incident.

Enable faults with PIPELINE_FAULT, comma separated, e.g. PIPELINE_FAULT=source_403.
"""

import logging
from dataclasses import dataclass
from typing import Literal, get_args

import httpx

from demo_pipeline.models import DailyRates, History, Slot, Status
from demo_pipeline.storage import Storage

log = logging.getLogger(__name__)

Fault = Literal[
    "source_403",  # the CDN blocks the runner's IP addresses
    "source_timeout",  # the source does not answer
    "format_change",  # the source changes its format
    "history_lost",  # the stored history disappears, as after a bad deploy
    "bad_secret",  # the token used to write data is wrong or expired
    "out_of_range",  # a wrong formula puts values out of scale
    "late_start",  # the scheduler starts the run hours late
]
ALL_FAULTS: tuple[Fault, ...] = get_args(Fault)

PRIMARY_HOST = "www.ecb.europa.eu"

# What a CDN typically answers to a blocked client.
CDN_BLOCK_PAGE = """<HTML><HEAD><TITLE>Access Denied</TITLE></HEAD><BODY>
<H1>Access Denied</H1>
You don't have permission to access "http://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
on this server.<P>
Reference #18.4f2d1402.1765726200.2b9c41e
</BODY></HTML>
"""


class UnknownFault(ValueError):
    pass


def parse_faults(value: str | None) -> frozenset[Fault]:
    """Parse PIPELINE_FAULT. Empty or "none" means no fault."""
    names = {n.strip() for n in (value or "").split(",")} - {"", "none"}
    unknown = names - set(ALL_FAULTS)
    if unknown:
        raise UnknownFault(
            f"unknown fault(s) {', '.join(sorted(unknown))}; known: {', '.join(ALL_FAULTS)}"
        )
    return frozenset(f for f in ALL_FAULTS if f in names)


class FaultyTransport(httpx.BaseTransport):
    """Wraps the real transport and breaks the answers of the primary source."""

    def __init__(self, inner: httpx.BaseTransport, faults: frozenset[Fault]) -> None:
        self.inner = inner
        self.faults = faults

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.host != PRIMARY_HOST:
            return self.inner.handle_request(request)
        if "source_timeout" in self.faults:
            raise httpx.ConnectTimeout("timed out", request=request)
        if "source_403" in self.faults:
            return httpx.Response(
                403, text=CDN_BLOCK_PAGE, headers={"Server": "AkamaiGHost"}, request=request
            )
        response = self.inner.handle_request(request)
        if "format_change" in self.faults and response.status_code == 200:
            response.read()
            # A plausible redesign: the date attribute is renamed and rates move to elements.
            changed = (
                response.text.replace("<Cube time=", "<Cube date=")
                .replace(" rate='", "><Rate>")
                .replace("'/>", "</Rate></Cube>")
            )
            return httpx.Response(200, text=changed, headers={"Content-Type": "text/xml"})
        return response

    def close(self) -> None:
        self.inner.close()


class HistoryLostStorage:
    """Storage that comes up empty, as if a deploy had wiped the data folder."""

    def __init__(self, inner: Storage) -> None:
        self.inner = inner

    def load_history(self) -> History:
        self.inner.load_history()  # same calls as normal, so the logs look the same
        return History()

    def save_history(self, history: History, message: str) -> None:
        self.inner.save_history(history, message)

    def load_status(self) -> Status | None:
        return self.inner.load_status()

    def save_status(self, status: Status, message: str) -> None:
        self.inner.save_status(status, message)


@dataclass(frozen=True)
class FaultSwitches:
    """The hooks the pipeline calls. With no faults enabled, each one is a no-op."""

    faults: frozenset[Fault] = frozenset()

    def skips(self, slot: Slot) -> bool:
        """late_start: the main slot does nothing, so the work falls to the catch-up slot."""
        return slot == "main" and "late_start" in self.faults

    def transport(self, inner: httpx.BaseTransport) -> httpx.BaseTransport:
        if self.faults & {"source_403", "source_timeout", "format_change"}:
            return FaultyTransport(inner, self.faults)
        return inner

    def token(self, token: str) -> str:
        if "bad_secret" in self.faults:
            return "ghp_" + "0" * 36  # well-formed, but not a valid token
        return token

    def storage(self, inner: Storage) -> Storage:
        if "history_lost" in self.faults:
            return HistoryLostStorage(inner)
        return inner

    def rates(self, rates: DailyRates) -> DailyRates:
        if "out_of_range" in self.faults:
            # A unit mix-up: rates stored as percentages.
            scaled = {c: round(v * 100, 6) for c, v in rates.rates.items()}
            return rates.model_copy(update={"rates": scaled})
        return rates
