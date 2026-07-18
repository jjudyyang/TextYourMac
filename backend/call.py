#!/usr/bin/env python3
"""Compatibility launcher for the call/audio Socket.IO server."""

from runpy import run_module


if __name__ == "__main__":
    run_module("app.calls.server", run_name="__main__")
