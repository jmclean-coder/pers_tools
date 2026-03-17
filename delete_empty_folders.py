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

Usage:
  Dry run (preview only, no deletions):
    python delete_empty_folders.py

  Actually delete:
    python delete_empty_folders.py --delete

  Also delete folders nested inside other empty folders:
    python delete_empty_folders.py --delete --deep
"""

import argparse
import os
import sys

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

SCOPES = ["https://www.googleapis.com/auth/drive"]
CREDENTIALS_FILE = "credentials.json"
TOKEN_FILE = "token.json"


def authenticate():
    """Authenticate and return a Google Drive service object."""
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

    return build("drive", "v3", credentials=creds)


def get_all_folders(service):
    """Return a list of all non-trashed folders in Drive."""
    folders = []
    page_token = None

    print("Fetching all folders...")
    while True:
        response = service.files().list(
            q="mimeType='application/vnd.google-apps.folder' and trashed=false",
            fields="nextPageToken, files(id, name, parents)",
            pageSize=1000,
            pageToken=page_token,
        ).execute()

        folders.extend(response.get("files", []))
        page_token = response.get("nextPageToken")
        if not page_token:
            break

    print(f"Found {len(folders)} total folders.\n")
    return folders


def is_empty(service, folder_id):
    """Return True if the folder has no children (files or subfolders)."""
    response = service.files().list(
        q=f"'{folder_id}' in parents and trashed=false",
        fields="files(id)",
        pageSize=1,
    ).execute()
    return len(response.get("files", [])) == 0


def find_empty_folders(service, folders):
    """Return a list of empty folder dicts."""
    print("Checking each folder for contents...")
    empty = []
    for i, folder in enumerate(folders, 1):
        print(f"  [{i}/{len(folders)}] Checking: {folder['name']}", end="\r")
        if is_empty(service, folder["id"]):
            empty.append(folder)
    print()  # newline after progress line
    return empty


def delete_folders(service, folders, dry_run=True):
    """Delete (or preview) a list of folders."""
    if not folders:
        print("No empty folders found.")
        return

    label = "DRY RUN - Would delete" if dry_run else "Deleting"
    print(f"\n{label} {len(folders)} empty folder(s):\n")

    deleted_count = 0
    error_count = 0

    for folder in folders:
        name = folder["name"]
        fid = folder["id"]
        if dry_run:
            print(f"  [DRY RUN] {name}  (id: {fid})")
        else:
            try:
                service.files().delete(fileId=fid).execute()
                print(f"  [DELETED] {name}  (id: {fid})")
                deleted_count += 1
            except HttpError as e:
                print(f"  [ERROR]   {name}  (id: {fid}) — {e}")
                error_count += 1

    print()
    if dry_run:
        print(f"Dry run complete. {len(folders)} folder(s) would be deleted.")
        print("Run with --delete to actually remove them.")
    else:
        print(f"Done. Deleted: {deleted_count}  |  Errors: {error_count}")
        if error_count:
            print("Note: Errors are often caused by insufficient permissions on shared folders.")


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

    service = authenticate()

    pass_number = 1
    while True:
        print(f"{'=' * 50}")
        if args.deep:
            print(f"Pass {pass_number}")
        print(f"{'=' * 50}")

        folders = get_all_folders(service)
        empty = find_empty_folders(service, folders)

        delete_folders(service, empty, dry_run=not args.delete)

        # In dry-run mode or non-deep mode, always stop after one pass
        if not args.delete or not args.deep or not empty:
            break

        pass_number += 1
        print("\nRe-scanning for newly emptied folders...\n")


if __name__ == "__main__":
    main()