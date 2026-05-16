#!/usr/bin/env python3
"""Entry point — run with: python run.py"""
import os
import sys

import uvicorn
from dotenv import load_dotenv

load_dotenv()

if __name__ == "__main__":
    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "8000"))
    reload = "--reload" in sys.argv or "-r" in sys.argv

    print(f"""
╔══════════════════════════════════════════════════╗
║     Crypto Trading Automation — Starting up      ║
╠══════════════════════════════════════════════════╣
║  Dashboard  →  http://localhost:{port:<5}            ║
║  Webhook    →  http://YOUR-IP:{port:<5}/webhook     ║
║  API docs   →  http://localhost:{port:<5}/docs       ║
╚══════════════════════════════════════════════════╝
""")

    uvicorn.run(
        "backend.main:app",
        host=host,
        port=port,
        reload=reload,
        log_level="info",
    )
