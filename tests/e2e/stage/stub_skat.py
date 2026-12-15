"""A stand-in for Skat's table page on its own https loopback port: it answers `/t/<id>` with a page that reports what
the sandboxed frame is allowed to do, greets the call with `ready` and lists the `hello` messages it receives, and
records the requests it receives. It needs no sign-in. A table whose person keys a test has set (`seat_keys`) posts
`seats` after each `hello` and lists the `placed` messages it receives; its page is see-through at its chairs. It lists
the `role` and `state` messages it receives apart from the `hello` ones, and a test posts from inside it with
`window.postToCall`."""

from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import uvicorn
from starlette.applications import Starlette
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Route

from hopin.stage.person_key import person_key
from hopin.stage.settings import StageApp
from tests.e2e.support.server import (
    LOOPBACK_HOST,
    bound_loopback_socket,
    port_of,
    serving,
)
from tests.support.served_certificate import ServedCertificate

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from starlette.requests import Request

TABLE_PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><meta name="color-scheme" content="dark"><title>Stub table</title>
<style>
html, body { background: transparent; }
#backdrop { position: fixed; inset: 0; z-index: -1; background: rgb(0, 0, 200); }
</style></head><body>
<div id="backdrop"></div>
<p id="table">Table __ID__</p>
<button id="capture" type="button">Capture</button>
<form id="form" action="/submitted" method="get">
<input name="marker" value="sent"><button id="submit" type="submit">Send</button></form>
<button id="again" type="button">Ready again</button>
<button id="wrong-table" type="button">Ready for another table</button>
<button id="stranger" type="button">Ready from a nested page</button>
<button id="sandboxed-stranger" type="button">Ready from a nested page of no origin</button>
<button id="reload" type="button">Reload</button>
<pre id="report">{}</pre>
<button id="post-seats" type="button">Post seats</button>
<pre id="hellos">[]</pre>
<pre id="seats">[]</pre>
<pre id="placed">[]</pre>
<pre id="roles">[]</pre>
<pre id="states">[]</pre>
<script>
const report = {};
const publish = () => { document.getElementById("report").textContent = JSON.stringify(report); };
const nameOf = (error) => (error && error.name) || String(error);
report.referrer = document.referrer;
try { top.location.href = "https://top-navigation.invalid/"; report.topNavigation = "allowed"; }
catch (error) { report.topNavigation = nameOf(error); }
navigator.mediaDevices.getUserMedia({ video: true, audio: true })
  .then(() => { report.getUserMedia = "granted"; }, (error) => { report.getUserMedia = nameOf(error); })
  .finally(publish);
alert("stub alert");
report.alert = "returned";
document.getElementById("capture").addEventListener("click", () => {
  navigator.mediaDevices.getDisplayMedia({ video: true })
    .then(() => { report.getDisplayMedia = "granted"; }, (error) => { report.getDisplayMedia = nameOf(error); })
    .finally(publish);
});
publish();
const callOrigin = location.ancestorOrigins[0];
const ready = (table) => ({ v: 1, type: "ready", table });
const hellos = [];
const placed = [];
const roles = [];
const states = [];
const roundHole = ({ x, y, w, h }) =>
  `M ${x} ${y + h / 2} A ${w / 2} ${h / 2} 0 1 1 ${x + w} ${y + h / 2} A ${w / 2} ${h / 2} 0 1 1 ${x} ${y + h / 2} Z`;
const rectHole = ({ x, y, w, h }, r) =>
  `M ${x + r} ${y} H ${x + w - r} A ${r} ${r} 0 0 1 ${x + w} ${y + r} V ${y + h - r} ` +
  `A ${r} ${r} 0 0 1 ${x + w - r} ${y + h} H ${x + r} A ${r} ${r} 0 0 1 ${x} ${y + h - r} ` +
  `V ${y + r} A ${r} ${r} 0 0 1 ${x + r} ${y} Z`;
const postSeats = async () => {
  const answer = await fetch("/keys/__ID__");
  if (answer.status !== 200) return;
  const keys = await answer.json();
  const side = Math.min(innerWidth * 0.3, innerHeight * 0.4);
  const places = [[0.05, 0.1], [0.6, 0.1], [0.3, 0.55]];
  const seats = keys.map((key, index) => {
    const box = { x: innerWidth * places[index][0], y: innerHeight * places[index][1], w: side, h: side };
    return index % 2 === 0
      ? { key, box, shape: "round" }
      : { key, box, shape: "rect", radius: { tl: 16, tr: 16, br: 16, bl: 16 } };
  });
  const holes = seats.map((seat) => (seat.shape === "round" ? roundHole(seat.box) : rectHole(seat.box, 16)));
  document.getElementById("backdrop").style.clipPath =
    `path(evenodd, "M 0 0 H ${innerWidth} V ${innerHeight} H 0 Z ${holes.join(" ")}")`;
  document.getElementById("seats").textContent = JSON.stringify(seats);
  parent.postMessage({ v: 1, type: "seats", table: "__ID__", seats }, callOrigin);
};
document.getElementById("post-seats").addEventListener("click", postSeats);
window.addEventListener("message", (event) => {
  if (event.source === parent && event.origin === callOrigin && event.data?.type === "placed") {
    placed.push(event.data);
    document.getElementById("placed").textContent = JSON.stringify(placed);
  } else if (event.source === parent && event.origin === callOrigin && event.data?.type === "role") {
    roles.push(event.data);
    document.getElementById("roles").textContent = JSON.stringify(roles);
  } else if (event.source === parent && event.origin === callOrigin && event.data?.type === "state") {
    states.push(event.data);
    document.getElementById("states").textContent = JSON.stringify(states);
  } else if (event.source === parent && event.origin === callOrigin) {
    hellos.push(event.data);
    document.getElementById("hellos").textContent = JSON.stringify(hellos);
    if (event.data?.type === "hello") postSeats();
  } else if (event.data === "posted") {
    document.body.dataset.posted = "yes";
  } else if (event.data?.heard !== undefined) {
    hellos.push(event.data);
    document.getElementById("hellos").textContent = JSON.stringify(hellos);
  }
});
document.getElementById("again").addEventListener("click", () => parent.postMessage(ready("__ID__"), callOrigin));
document.getElementById("wrong-table").addEventListener("click", () => {
  parent.postMessage(ready("f".repeat(32)), callOrigin);
});
const intrude = (sandbox) => {
  const nested = document.createElement("iframe");
  if (sandbox) nested.setAttribute("sandbox", "allow-scripts");
  const greeting = `parent.parent.postMessage(${JSON.stringify(ready("__ID__"))}, ${JSON.stringify(callOrigin)});`;
  const forward = `addEventListener("message", (event) => parent.postMessage({ heard: event.data }, "*"));`;
  nested.srcdoc = `<script>${forward} ${greeting} parent.postMessage("posted", "*");<\\/script>`;
  document.body.append(nested);
};
document.getElementById("stranger").addEventListener("click", () => intrude(false));
document.getElementById("sandboxed-stranger").addEventListener("click", () => intrude(true));
window.postToCall = (message) => parent.postMessage({ v: 1, table: "__ID__", ...message }, callOrigin);
document.getElementById("reload").addEventListener("click", () => location.reload());
parent.postMessage(ready("__ID__"), callOrigin);
</script></body></html>"""


@dataclass
class StubSkat:
    """The stub's origin, and the paths and `Referer` headers of the requests it has answered."""

    origin: str
    paths: list[str] = field(default_factory=list)
    referers: list[str | None] = field(default_factory=list)
    keys_by_table: dict[str, list[str]] = field(default_factory=dict)

    def seat_keys(self, table_id: str, issuer: str, *account_ids: str) -> list[str]:
        """Seat the accounts at the table's chairs in order, each with the key hopin derives for it, and answer them."""
        keys = [person_key(self.app.name, issuer, account, table_id) for account in account_ids]
        self.keys_by_table[table_id] = keys
        return keys

    @property
    def app(self) -> StageApp:
        """The registry entry that frames the stub's tables."""
        return StageApp(name="skat", title="Skat", origin=self.origin, frame_path="/t/{context}")


def _app(stub: StubSkat) -> Starlette:
    async def table(request: Request) -> Response:
        stub.paths.append(request.url.path + "?" + request.url.query)
        stub.referers.append(request.headers.get("referer"))
        return HTMLResponse(TABLE_PAGE.replace("__ID__", request.path_params["table_id"]))

    async def submitted(request: Request) -> Response:
        stub.paths.append(request.url.path)
        return JSONResponse({"submitted": True})

    async def keys(request: Request) -> Response:
        seated = stub.keys_by_table.get(request.path_params["table_id"])
        return Response(status_code=404) if seated is None else JSONResponse(seated)

    return Starlette(
        routes=[Route("/t/{table_id}", table), Route("/keys/{table_id}", keys), Route("/submitted", submitted)]
    )


@contextmanager
def running_stub_skat(tls_directory: Path) -> Iterator[StubSkat]:
    """Serve the stub over https on a free loopback port until the block ends."""
    listener = bound_loopback_socket()
    port = port_of(listener)
    certificate = ServedCertificate.write(tls_directory, (LOOPBACK_HOST,))
    stub = StubSkat(f"https://{LOOPBACK_HOST}:{port}")
    server = uvicorn.Server(
        uvicorn.Config(
            _app(stub),
            ssl_keyfile=str(certificate.key_file),
            ssl_certfile=str(certificate.certificate_file),
            log_level="warning",
        )
    )
    with serving(server, listener):
        yield stub
