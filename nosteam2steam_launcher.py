#!/usr/bin/env python3
"""
Root entry point for NoSteam2Steam.
Delegates execution to the nosteam2steam package in src layout.
"""
from pathlib import Path
import sys

# Ensure src/ layout is accessible on sys.path
_SRC_DIR = Path(__file__).resolve().parent / "src"
if _SRC_DIR.exists() and str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from nosteam2steam.app import main

if __name__ == "__main__":
    main()
