"""Serve only a verified synthetic library, on a fresh IPv4 loopback port."""

from __future__ import annotations

import dataclasses
import socket

import starlette.datastructures as data
import starlette.responses as responses
import starlette.types as asgi
import uvicorn

import tools.library_pilot.readiness as readiness


@dataclasses.dataclass(frozen=True, slots=True)
class LocalReads:
    """Enforce the single local authority independently of proxy headers.

    Parameters
    ----------
    library
        In-memory result of the HTTP readiness probes.
    port
        Actual port allocated by the loopback listener.
    """

    library: readiness.VerifiedLibrary
    port: int

    async def __call__(
        self, scope: asgi.Scope, receive: asgi.Receive, send: asgi.Send
    ) -> None:
        """Reject non-local or cross-site reads before invoking the routers.

        Parameters
        ----------
        scope, receive, send
            ASGI protocol arguments. The listener disables WebSockets and
            lifespan events and never trusts forwarded addresses.
        """
        # In-process clients can send lifecycle events without HTTP headers.
        if scope["type"] == "lifespan":
            await self.library.application(scope, receive, send)
            return
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        headers: data.Headers = data.Headers(scope=scope)
        authority: str = f"127.0.0.1:{self.port}"
        if (
            scope["type"] != "http"
            or not scope.get("client")
            or scope["client"][0] != "127.0.0.1"
            or headers.getlist("host") != [authority]
            or headers.getlist("origin") not in ([], [f"http://{authority}"])
            or headers.getlist("sec-fetch-site")
            not in ([], ["none"], ["same-origin"])
        ):
            await responses.Response(status_code=403)(scope, receive, send)
            return
        if scope["method"] != "GET":
            await responses.Response(status_code=405, headers={"Allow": "GET"})(
                scope, receive, send
            )
            return

        async def no_store(message: asgi.Message) -> None:
            """Prevent caching for both successful reads and errors.

            Parameters
            ----------
            message
                One ASGI event from the library application.
            """
            if message["type"] == "http.response.start":
                outgoing: data.MutableHeaders = data.MutableHeaders(
                    scope=message
                )
                outgoing["Cache-Control"] = "no-store"
                outgoing["Referrer-Policy"] = "no-referrer"
            await send(message)

        await self.library.application(scope, receive, no_store)


def serve(*, library: readiness.VerifiedLibrary) -> None:
    """Start an operator-requested listener until interrupted.

    Parameters
    ----------
    library
        Successful check result, after the synthetic workspace was removed.
    """
    with socket.socket(
        family=socket.AF_INET, type=socket.SOCK_STREAM
    ) as listener:
        listener.bind(("127.0.0.1", 0))
        port: int = listener.getsockname()[1]
        server: uvicorn.Server = uvicorn.Server(
            config=uvicorn.Config(
                app=LocalReads(library=library, port=port),
                host="127.0.0.1",
                port=port,
                interface="asgi3",
                workers=1,
                proxy_headers=False,
                forwarded_allow_ips=[],
                access_log=False,
                # Access logging alone does not suppress ASGI tracebacks.
                # Keep this configuration inside the stand-alone process.
                log_config={
                    "version": 1,
                    "disable_existing_loggers": False,
                    "handlers": {"discard": {"class": "logging.NullHandler"}},
                    "loggers": {
                        name: {"handlers": ["discard"], "propagate": False}
                        for name in ("uvicorn", "uvicorn.error", "uvicorn.asgi")
                    },
                },
                lifespan="off",
                ws="none",
                server_header=False,
            )
        )
        listener.listen()
        print(f"http://127.0.0.1:{port}/api/references", flush=True)
        try:
            server.run(sockets=[listener])
        except KeyboardInterrupt:
            # Uvicorn replays SIGINT after its graceful shutdown.
            return
