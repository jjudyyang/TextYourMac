#!/usr/bin/env python3
"""Compatibility launcher for the central backend server."""

from runpy import run_module


if __name__ == "__main__":
    run_module("app.main", run_name="__main__")
