"""Verify the retained HTTP search contract with Search-owned chunks.

The artifact owner is the search router boundary. These tests provide routine
software-verification evidence for request validation and response projection;
they do not establish retrieval quality, corpus authority, or deployment
readiness.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx2
import projectkoios.api.routers.search as search_router
import projectkoios.search.code_search_chunk as code_search_chunk
import projectkoios.search.models as search_models
import pytest
from fastapi import FastAPI


class FakeSearchService:
    """Return one deterministic Search-owned code chunk for router tests."""

    def search(
        self,
        query: str,
        *,
        limit: int = 10,
    ) -> list[search_models.ChunkSearchResult]:
        """Return the bounded fixture result independently of query scoring.

        Parameters
        ----------
        query
            Query accepted through the public provider protocol.
        limit
            Maximum number of results requested by the router.

        Returns
        -------
        list of ChunkSearchResult
            At most ``limit`` deterministic fixture results.

        Notes
        -----
        The fake isolates the external search boundary. It does not reproduce
        or make claims about the Search-owned scoring algorithm.
        """

        del query
        results: list[search_models.ChunkSearchResult] = [
            search_models.ChunkSearchResult(
                chunk=code_search_chunk.CodeSearchChunk(
                    source_path=Path("knowledge/quantum/particle_in_a_box.md"),
                    source_kind="note",
                    language="markdown",
                    chunk_index=0,
                    start_line=1,
                    end_line=1,
                    text=(
                        "The particle in a box is the canonical Dirichlet "
                        "boundary condition problem."
                    ),
                ),
                score=1.0,
            )
        ]
        return results[:limit]


class TestSearchRouter:
    """Own HTTP behavior tests for ``create_search_router``."""

    @pytest.fixture
    def app(self) -> FastAPI:
        """Create an isolated application containing the search router.

        Returns
        -------
        FastAPI
            Application backed by the deterministic external-boundary fake.
        """

        application: FastAPI = FastAPI()
        application.include_router(
            search_router.create_search_router(FakeSearchService())
        )
        return application

    async def _send(
        self,
        *,
        app: FastAPI,
        path: str,
        payload: dict[str, object],
    ) -> httpx2.Response:
        """Send one request through an in-process ASGI transport.

        Parameters
        ----------
        app
            Isolated FastAPI application under test.
        path
            Router-relative request path.
        payload
            JSON-compatible request mapping.

        Returns
        -------
        httpx2.Response
            Completed in-process HTTP response.
        """

        transport: httpx2.ASGITransport = httpx2.ASGITransport(app=app)
        async with httpx2.AsyncClient(
            transport=transport,
            base_url="http://test",
        ) as client:
            response: httpx2.Response = await client.post(
                url=path,
                json=payload,
            )
        return response

    def _post(
        self,
        *,
        app: FastAPI,
        path: str,
        payload: dict[str, object],
    ) -> httpx2.Response:
        """Run one isolated asynchronous request to completion.

        Parameters
        ----------
        app
            Isolated FastAPI application under test.
        path
            Router-relative request path.
        payload
            JSON-compatible request mapping.

        Returns
        -------
        httpx2.Response
            Completed in-process HTTP response.
        """

        response: httpx2.Response = asyncio.run(
            self._send(app=app, path=path, payload=payload)
        )
        return response

    def test__search_endpoint__returns_results(self, app: FastAPI) -> None:
        """Project the Search-owned chunk through the stable HTTP DTO.

        Parameters
        ----------
        app
            Isolated application containing the router under test.

        Notes
        -----
        Exact response equality is the HTTP projection oracle. Passing does not
        establish retrieval quality or deployment acceptance.
        """

        response: httpx2.Response = self._post(
            app=app,
            path="/search",
            payload={"query": "particle", "limit": 10},
        )
        assert response.status_code == 200

        data: object = response.json()
        assert data == [
            {
                "title": "particle_in_a_box.md",
                "path": "knowledge/quantum/particle_in_a_box.md",
                "snippet": (
                    "The particle in a box is the canonical Dirichlet "
                    "boundary condition problem."
                ),
                "score": 1.0,
                "object_type": "note",
            }
        ]

    def test__search_endpoint__rejects_empty_query(
        self,
        app: FastAPI,
    ) -> None:
        """Reject an empty query through request-model validation.

        Parameters
        ----------
        app
            Isolated application containing the router under test.
        """

        response: httpx2.Response = self._post(
            app=app,
            path="/search",
            payload={"query": "", "limit": 10},
        )
        assert response.status_code == 422

    def test__search_endpoint__rejects_limit_above_maximum(
        self,
        app: FastAPI,
    ) -> None:
        """Reject a result limit above the HTTP contract maximum.

        Parameters
        ----------
        app
            Isolated application containing the router under test.
        """

        response: httpx2.Response = self._post(
            app=app,
            path="/search",
            payload={"query": "particle", "limit": 100},
        )
        assert response.status_code == 422

    def test__search_endpoint__rejects_unsupported_filters(
        self,
        app: FastAPI,
    ) -> None:
        """Reject unknown filter fields rather than silently ignoring them.

        Parameters
        ----------
        app
            Isolated application containing the router under test.
        """

        response: httpx2.Response = self._post(
            app=app,
            path="/search",
            payload={"query": "particle", "object_types": ["note"]},
        )
        assert response.status_code == 422
