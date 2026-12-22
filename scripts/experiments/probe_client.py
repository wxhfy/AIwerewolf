"""Explicit opt-in for one model on a fixed probe. Never read credentials from a repository file."""

import logging
import os
from contextlib import contextmanager

from scripts.experiments.track_b_model_pair import CLOUD_MODELS
from scripts.experiments.track_b_model_pair import CloudCalls


def add_route(parser, *, required=False):
    route = parser.add_mutually_exclusive_group(required=required)
    route.add_argument("--local-port", type=int)
    route.add_argument("--siliconflow", action="store_true", help="Use SiliconFlow for synthetic turns only")
    parser.add_argument("--model", required=required)


@contextmanager
def probe_client(parser, args):
    if (args.local_port is not None or args.siliconflow) != bool(args.model):
        parser.error("Supply a route and model together")
    if not args.model:
        yield None
        return
    if args.siliconflow:
        if args.model not in CLOUD_MODELS or not os.getenv("SILICONFLOW_API_KEY", "").strip():
            parser.error("Use a supported SiliconFlow model and set SILICONFLOW_API_KEY")
        provider = "siliconflow"
        url = "https://api.siliconflow.cn/v1"
        params = {"timeout": 90, "max_retries": 1}
    else:
        if not 1 <= args.local_port <= 65535:
            parser.error("Invalid local port")
        provider = "deepseek"
        url = f"http://127.0.0.1:{args.local_port}/v1"
        params = {"api_key": "local", "timeout": 165, "max_retries": 0}
    from backend.llm import create_client

    # The provider caps read time at construction. Keep the game-loop default
    # outside this CLI and honor an explicit operator cap, even for local probes.
    previous_env = {k: os.getenv(k) for k in ("AIWEREWOLF_SKIP_DOTENV", "LLM_TIMEOUT_SECONDS")}
    try:
        os.environ["AIWEREWOLF_SKIP_DOTENV"] = "true"
        if not os.getenv("LLM_TIMEOUT_SECONDS", "").strip():
            os.environ["LLM_TIMEOUT_SECONDS"] = str(params["timeout"])
        client = create_client(provider=provider, model=args.model, base_url=url, **params)
    finally:
        for key, value in previous_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    previous = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        if client.base_url.rstrip("/") != url or client.model != args.model or client.provider != provider:
            raise RuntimeError("Unexpected model route")
        client.supports_tool_calling = False
        yield CloudCalls(client) if args.siliconflow else client
    finally:
        logging.disable(previous)
        client.close()


def provenance(args, client):
    return {
        "provider": "siliconflow" if args.siliconflow else "loopback" if client else None,
        "model": args.model,
        "cloud_calls": client.report() if args.siliconflow else None,
    }
