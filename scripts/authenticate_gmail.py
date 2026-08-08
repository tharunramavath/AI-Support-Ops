"""
CLI utility to authenticate with Gmail and generate the local OAuth token.
Run this script in an interactive terminal.
"""
from __future__ import annotations

import sys
import os
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from agents.tools.gmail_tool import _get_credentials
from config.settings import get_settings


def main():
    print("=== Gmail Authentication Setup ===")
    settings = get_settings()
    token_path = Path(settings.gmail_token_file)

    if token_path.exists():
        print(f"Token file already exists at: {token_path.resolve()}")
        overwrite = input("Do you want to overwrite it and re-authenticate? (y/n): ").strip().lower()
        if overwrite != "y":
            print("Aborted.")
            return

    print("\nInitiating Google OAuth flow...")
    print("If a browser window does not open automatically, please click the link displayed below.")
    
    try:
        creds = _get_credentials()
        if creds and creds.valid:
            print("\n==================================================")
            print("✅ Gmail successfully authenticated!")
            print(f"Token saved to: {token_path.resolve()}")
            print("==================================================")
        else:
            print("\n❌ Authentication failed (credentials invalid).")
    except Exception as e:
        print(f"\n❌ Error during authentication: {e}")
        print("\nEnsure that:")
        print("1. GMAIL_CLIENT_ID and GMAIL_CLIENT_SECRET are correctly set in your .env file.")
        print("2. You are running this command in an interactive terminal.")


if __name__ == "__main__":
    main()
