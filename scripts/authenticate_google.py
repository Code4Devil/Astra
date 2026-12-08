#!/usr/bin/env python3
"""
Interactive Google OAuth Authentication Script for Astra 2.0.

Authenticates Google Calendar and/or Gmail services.
Prints diagnostic information (Project ID, Client ID, Scopes)
and starts the local OAuth server on port 8088 (Calendar) / 8089 (Gmail).
"""

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

# Ensure src is on python path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from astra.config.xdg import get_config_dir, get_data_dir
from astra.integrations.calendar.auth import GoogleCalendarAuth
from astra.integrations.gmail.auth import GoogleGmailAuth


def print_diagnostics(creds_path: Path):
    print("=" * 60)
    print("Google OAuth Configuration Diagnostics")
    print("=" * 60)
    print(f"Credentials File: {creds_path}")
    if not creds_path.exists():
        print("ERROR: Credentials file does not exist!")
        return False

    try:
        with open(creds_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        client_info = data.get("installed") or data.get("web") or {}
        project_id = client_info.get("project_id", "UNKNOWN")
        client_id = client_info.get("client_id", "UNKNOWN")
        redirect_uris = client_info.get("redirect_uris", [])

        print(f"Project ID in Credentials: {project_id}")
        print(f"Client ID:                {client_id[:20]}...{client_id[-15:] if len(client_id) > 35 else ''}")
        print(f"Redirect URIs:            {redirect_uris}")
        print("-" * 60)
        print("IMPORTANT CHECKLIST:")
        print(f"1. In Google Cloud Console, verify you are viewing Project ID: {project_id}")
        print("2. In 'OAuth consent screen', either:")
        print("   - Click 'PUBLISH APP' to switch from 'Testing' to 'In production' (recommended), OR")
        print("   - In 'Test users', ensure your exact email is added and saved.")
        print("3. In 'Enabled APIs & Services', ensure Google Calendar API and Gmail API are enabled.")
        print("=" * 60)
        print()
        return True
    except Exception as e:
        print(f"Error parsing credentials: {e}")
        return False


async def authenticate_service(service_name: str):
    config_dir = get_config_dir()
    data_dir = get_data_dir()

    if service_name == "calendar":
        print(f"\n>>> Starting Google Calendar Authentication (Port 8088)...")
        auth = GoogleCalendarAuth()
        if not print_diagnostics(auth.credentials_path):
            return False
        res = await auth.start_auth_flow(port=8088)
        print(f"Result: {res}")
        if res.get("status") == "success":
            # Also sync token to config dir as backup
            token_src = auth.token_path
            token_dst = config_dir / token_src.name
            if token_src.exists():
                token_dst.write_text(token_src.read_text())
                print(f"Token saved to: {token_src} and {token_dst}")
            return True
        return False

    elif service_name == "gmail":
        print(f"\n>>> Starting Google Gmail Authentication (Port 8089)...")
        auth = GoogleGmailAuth()
        if not print_diagnostics(auth.credentials_path):
            return False
        res = await auth.start_auth_flow(port=8089)
        print(f"Result: {res}")
        if res.get("status") == "success":
            # Also sync token to config dir as backup
            token_src = auth.token_path
            token_dst = config_dir / token_src.name
            if token_src.exists():
                token_dst.write_text(token_src.read_text())
                print(f"Token saved to: {token_src} and {token_dst}")
            return True
        return False

    elif service_name == "all":
        cal_ok = await authenticate_service("calendar")
        gmail_ok = await authenticate_service("gmail")
        return cal_ok and gmail_ok

    else:
        print(f"Unknown service: {service_name}")
        return False


def main():
    parser = argparse.ArgumentParser(description="Authenticate Google services for Astra 2.0")
    parser.add_argument(
        "--service",
        choices=["calendar", "gmail", "all"],
        default="all",
        help="Service to authenticate (default: all)",
    )
    args = parser.parse_args()

    success = asyncio.run(authenticate_service(args.service))
    if success:
        print("\nAll requested Google authentications completed successfully!")
    else:
        print("\nAuthentication was not completed or encountered an issue.")


if __name__ == "__main__":
    main()
