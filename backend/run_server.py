"""PyInstaller 独立 Sidecar 启动入口。"""
from __future__ import annotations

import argparse
import os
import sys

import uvicorn

from app.main import app


def main() -> int:
    parser = argparse.ArgumentParser(description="BiliTune Local Backend Server")
    parser.add_argument("--host", default=os.environ.get("BILITUNE_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("BILITUNE_PORT", "18765")))
    args = parser.parse_args()

    uvicorn.run(
        app,
        host=args.host,
        port=args.port,
        log_level="info",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
