import asyncio
import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Literal
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, PlainTextResponse
from pydantic import Field

from .graph import Options, State, run
from .models import ContractModel, Fixture, Mode
from .reporting import render

logger = logging.getLogger(__name__)


class RunRequest(ContractModel):
    fixture: Fixture
    mode: Mode = "offline"
    count: int = Field(default=10, ge=1, le=40)
    parallel: bool = True
    concurrency: int = Field(default=8, ge=1, le=16)
    faulty: bool = False


@dataclass
class RunRecord:
    status: Literal["queued", "running", "completed", "failed", "cancelled"] = "queued"
    state: State | None = None
    error: str | None = None


def create_app() -> FastAPI:
    records: dict[str, RunRecord] = {}
    tasks: set[asyncio.Task] = set()
    active = asyncio.Semaphore(2)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        pending = list(tasks)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)

    app = FastAPI(title="FlowGuard", version="0.1.0", lifespan=lifespan)

    async def process(run_id, request):
        record = records[run_id]
        try:
            async with active:
                record.status = "running"
                record.state = await run(
                    Options(
                        fixture=request.fixture,
                        mode=request.mode,
                        count=request.count,
                        parallel=request.parallel,
                        concurrency=request.concurrency,
                        fault="all" if request.faulty else None,
                        run_id=run_id,
                    )
                )
                record.status = "completed"
        except asyncio.CancelledError:
            record.status = "cancelled"
            raise
        except Exception as exc:
            logger.warning(
                "flowguard_run_failed run=%s type=%s", run_id, type(exc).__name__
            )
            record.status = "failed"
            record.error = (
                "Run failed. Check local configuration and provider availability."
            )

    def lookup(run_id):
        if run_id not in records:
            raise HTTPException(404, "Unknown run")
        return records[run_id]

    def completed(run_id):
        record = lookup(run_id)
        if record.status != "completed" or record.state is None:
            raise HTTPException(409, "Run has no completed results")
        return record.state

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    @app.post("/runs", status_code=202)
    async def start(request: RunRequest):
        # Live calls are opt-in at the CLI, keeping local service requests cost-free by default.
        if request.mode != "offline":
            raise HTTPException(422, "The service supports offline runs")
        if len(tasks) >= 12:
            raise HTTPException(429, "Too many queued runs")
        if len(records) >= 100:
            for key, old in records.items():
                if old.status in {"completed", "failed", "cancelled"}:
                    del records[key]
                    break
        run_id = uuid4().hex
        records[run_id] = RunRecord()
        task = asyncio.create_task(process(run_id, request))
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        return {"run_id": run_id, "status": "queued"}

    @app.get("/runs/{run_id}")
    async def status(run_id: str):
        record = lookup(run_id)
        return {"run_id": run_id, "status": record.status, "error": record.error}

    @app.get("/runs/{run_id}/workflows")
    async def workflows(run_id: str):
        state = completed(run_id)
        return {
            "workflows": list(state["accepted"].values()),
            "issues": state["issues"],
            "results": state.get("results", []),
            "traces": state["traces"],
        }

    @app.get("/runs/{run_id}/report")
    async def report(run_id: str, format: Literal["json", "markdown", "html"] = "json"):
        result = completed(run_id)["report"]
        if format == "json":
            return result
        if format == "html":
            return HTMLResponse(render(result, format))
        return PlainTextResponse(render(result, format), media_type="text/markdown")

    @app.get("/runs/{run_id}/metrics")
    async def metrics(run_id: str):
        return completed(run_id)["report"].model_dump(exclude={"findings"})

    return app


app = create_app()
