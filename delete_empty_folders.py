"""
Google Drive - Delete Empty Folders
====================================
Setup:
  1. Go to https://console.cloud.google.com
  2. Create a project and enable the Google Drive API
  3. Create OAuth 2.0 credentials (Desktop app) and download as credentials.json
  4. Place credentials.json in the same directory as this script
  5. Install dependencies:
       pip install google-api-python-client google-auth-oauthlib

Commands:
  Dry run (preview only, no deletions):
    python delete_empty_folders.py

  Actually delete:
    python delete_empty_folders.py --delete

  Also delete folders nested inside other empty folders:
    python delete_empty_folders.py --delete --deep

Safety:
  Folders shared with you (where you are NOT the owner) are always skipped.
"""

import argparse
import os
import sys
import time
from datetime import datetime

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

SCOPES = ["https://www.googleapis.com/auth/drive"]
CREDENTIALS_FILE = "credentials.json"
TOKEN_FILE = "token.json"

# ─────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────

def fmt_duration(seconds):
    """Format a duration in seconds as HH:MM:SS."""
    seconds = int(seconds)
    h, rem  = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"

def fmt_bytes(num_bytes):
    """Format a byte count as human-readable (KB, MB, GB, etc)."""
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if num_bytes < 1024:
            return f"{num_bytes:.2f} {unit}"
        num_bytes /= 1024
    return f"{num_bytes:.2f} PB"

def timestamp():
    """Return current time as a formatted string."""
    return datetime.now().strftime("%Y-%m-%d_%H:%M:%S")

def print_rule(width=56):
    """Print a horizontal rule line."""
    print("=" * width)

# ─────────────────────────────────────────────
# Auth
# ─────────────────────────────────────────────

def authenticate():
    """Authenticate and return a (Google Drive service object, my_email) tuple."""
    creds = None

    if os.path.exists(TOKEN_FILE):
        creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not os.path.exists(CREDENTIALS_FILE):
                print(f"ERROR: '{CREDENTIALS_FILE}' not found.")
                print("Download it from Google Cloud Console > APIs & Services > Credentials.")
                sys.exit(1)
            flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_FILE, SCOPES)
            creds = flow.run_local_server(port=0)
        with open(TOKEN_FILE, "w") as token:
            token.write(creds.to_json())

    service = build("drive", "v3", credentials=creds)

    # Get the authenticated user's email for ownership checks
    about = service.about().get(fields="user").execute()
    my_email = about["user"]["emailAddress"]
    print(f"Authenticated as: {my_email}\n")

    return service, my_email

# ─────────────────────────────────────────────
# Drive helpers
# ─────────────────────────────────────────────

def get_owned_folders(service, my_email):
    """
    Fetch all non-trashed folders and split into owned vs shared.
    Returns (owned_folders, skipped_count).
    """
    print("Fetching owned folders...")
    folders, page_token = [], None

    while True:
        response = service.files().list(
            q="mimeType='application/vnd.google-apps.folder' and trashed=false",
            fields="nextPageToken, files(id, name, owners)",
            pageSize=1000,
            pageToken=page_token,
        ).execute()

        folders.extend(response.get("files", []))
        page_token = response.get("nextPageToken")
        if not page_token:
            break
    owned, skipped_count = [], 0
    for folder in folders:
        owners_emails = [o.get("emailAddress", "") for o in folder.get("owners", [])]
        if my_email in owners_emails:
            owned.append(folder)
        else:
            skipped_count += 1

    print(f"  Total folders found:     {len(folders)}")
    print(f"  Owned by you:            {len(owned)}")
    print(f"  Shared/not owned (skipped): {skipped_count}")
    return owned, skipped_count


def is_empty_folder(service, folder_id):
    """Return True if the folder has no children (files or subfolders)."""
    response = service.files().list(
        q=f"'{folder_id}' in parents and trashed=false",
        fields="files(id)",
        pageSize=1,
    ).execute()
    return len(response.get("files", [])) == 0


def find_empty_folders(service, folders):
    """Check each owned folder for children. Return empty ones."""
    print(f"\nChecking {len(folders)} owned folders for contents...")
    empty = []
    total = len(folders)

    for i, folder in enumerate(folders, 1):
        print(f"  [{i}/{total}] {folder['name'][:65]:<65}", end="\r")
        if is_empty_folder(service, folder["id"]):
            empty.append(folder)
    print()  # newline after progress line
    print(f"  Empty owned folders found: {len(empty)}")
    return empty

def build_folder_path(service, folder, path_cache):
    """
    Recursively build the full Drive path for a folder.
    Results are cached in path_cache to avoid redundant API calls.
    """
    fid = folder["id"]
    if fid in path_cache:
        return path_cache[fid]

    parents = folder.get("parents", [])
    if not parents:
        path_cache[fid] = folder["name"]
        return folder["name"]

    parent_id = parents[0]
    if parent_id in path_cache:
        parent_path = path_cache[parent_id]
    else:
        try:
            parent = service.files().get(
                fileId=parent_id, fields="id, name, parents"
            ).execute()
            parent_path = build_folder_path(service, parent, path_cache)
        except HttpError:
            parent_path = "?"

    full_path = f"{parent_path}/{folder['name']}"
    path_cache[fid] = full_path
    return full_path

def delete_folders(service, folders, dry_run=True):
    """Delete (or preview) a list of empty owned folders."""
    if not folders:
        print("\nNothing to delete.")
        return 0, 0

    if dry_run:
        print(f"\n[DRY RUN] {len(folders)} folder(s) would be deleted:\n")
        for folder in folders:
            print(f"  [DRY RUN] {folder['name']}  (id: {folder['id']})")
        print(f"\nRun with --delete to actually remove them.")
        return 0, 0

    print(f"\nDeleting {len(folders)} empty folder(s):\n")
    deleted_count = 0
    error_count = 0
    error_list = []

    for folder in folders:
        name = folder["name"]
        fid = folder["id"]
        try:
            service.files().delete(fileId=fid).execute()
            print(f"  [DELETED] {name}  (id: {fid})")
            deleted_count += 1
        except HttpError as e:
            print(f"  [ERROR]   {name}  (id: {fid}) — {e}")
            error_count += 1
            error_list.append((name, fid, str(e)))

    if error_list:
        print("\nError details:")
        for name, fid, msg in error_list:
            print(f"  - {name} ({fid}): {msg}")

    return deleted_count, error_count

def print_summary(timings, total_elapsed, skipped_shared, total_deleted, total_errors, dry_run):
    """Print a formatted timing and results table."""
    width = 54
    print("\n" + "=" * width)
    print("  SUMMARY")
    print("=" * width)
    print(f"  {'Method':<34} {'Duration':>10}")
    print(f"  {'-'*34} {'-'*10}")
    for label, duration in timings:
        print(f"  {label:<34} {fmt_duration(duration):>10}")
    print(f"  {'-'*34} {'-'*10}")
    print(f"  {'TOTAL':<34} {fmt_duration(total_elapsed):>10}")
    print("=" * width)
    print(f"  Shared folders skipped:        {skipped_shared}")
    if dry_run:
        print(f"  Mode:                          DRY RUN (no changes made)")
    else:
        print(f"  Folders deleted:               {total_deleted}")
        print(f"  Errors:                        {total_errors}")
    print("=" * width + "\n")

def main():
    parser = argparse.ArgumentParser(description="Delete empty folders from Google Drive.")
    parser.add_argument(
        "--delete",
        action="store_true",
        help="Actually delete folders (default is dry run / preview only)",
    )
    parser.add_argument(
        "--deep",
        action="store_true",
        help="Repeat until no empty folders remain (handles nested empty folders)",
    )
    args = parser.parse_args()

    total_start = time.time()
    timings = []
    total_deleted = 0
    total_errors = 0
    total_skipped_shared = 0

    # --- authenticate ---
    t = time.time()
    service, my_email = authenticate()
    timings.append(("authenticate()", time.time() - t))

    pass_number = 1
    while True:
        print(f"\n{'=' * 54}")
        if args.deep:
            print(f"  Pass {pass_number}")
        print(f"{'=' * 54}\n")

        # --- get_all_folders ---
        t = time.time()
        owned_folders, skipped_shared = get_all_folders(service, my_email)
        label = f"get_all_folders() [pass {pass_number}]" if args.deep else "get_all_folders()"
        elapsed = time.time() - t
        timings.append((label, elapsed))
        print(f"  ⏱  {fmt_duration(elapsed)}")
        total_skipped_shared += skipped_shared

        # --- find_empty_folders ---
        t = time.time()
        empty = find_empty_folders(service, owned_folders)
        label = f"find_empty_folders() [pass {pass_number}]" if args.deep else "find_empty_folders()"
        elapsed = time.time() - t
        timings.append((label, elapsed))
        print(f"  ⏱  {fmt_duration(elapsed)}")

        # --- delete_folders ---
        t = time.time()
        deleted, errors = delete_folders(service, empty, dry_run=not args.delete)
        label = f"delete_folders() [pass {pass_number}]" if args.deep else "delete_folders()"
        elapsed = time.time() - t
        timings.append((label, elapsed))
        print(f"  ⏱  {fmt_duration(elapsed)}")
        total_deleted += deleted
        total_errors += errors

        if not args.delete or not args.deep or not empty:
            break

        pass_number += 1
        print("\nRe-scanning for newly emptied folders...")

    total_elapsed = time.time() - total_start
    print_summary(timings, total_elapsed, total_skipped_shared, total_deleted, total_errors, dry_run=not args.delete)


if __name__ == "__main__":
    main()