import io
import os
import threading
import tomllib
from typing import Optional
from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaIoBaseDownload


class GDriveHelper:

    SCOPES = ["https://www.googleapis.com/auth/drive"]

    def __init__(self):
        with open("config/kcd-inventory-config.toml", "rb") as file:
            config = tomllib.load(file)

        self.folder_id = config["gdrive_folder"]

        self.creds = service_account.Credentials.from_service_account_file(
            "config/kcd-inventory-gdrive-credentials.json", scopes=self.SCOPES
        )

        self.service_account_email = self.creds.service_account_email
        self._thread_local = threading.local()

    def _get_service(self):
        """Returns a thread-local Google Drive API service instance."""
        if not hasattr(self._thread_local, "service"):
            self._thread_local.service = build(
                "drive", "v3", credentials=self.creds, cache_discovery=False
            )
        return self._thread_local.service

    def get_folder_contents(
        self, folder_id: Optional[str] = None
    ) -> list[dict[str, str]]:
        """Returns files and subfolders inside the requested Drive folder."""
        service = self._get_service()
        folder_id = folder_id or self.folder_id
        try:
            folder = (
                service.files()
                .get(
                    fileId=folder_id,
                    fields="id,driveId",
                    supportsAllDrives=True,
                )
                .execute()
            )
        except HttpError as error:
            if error.resp.status != 404:
                raise
            raise PermissionError(
                f"Google Drive folder {folder_id!r} was not found or is not "
                f"shared with service account {self.service_account_email!r}."
            ) from error

        query = f"'{folder_id}' in parents and trashed = false"
        all_files = []
        page_token = None
        list_options: dict[str, bool | str] = {
            "supportsAllDrives": True,
            "includeItemsFromAllDrives": True,
        }
        if drive_id := folder.get("driveId"):
            list_options.update(corpora="drive", driveId=drive_id)

        while True:
            response = (
                service.files()
                .list(
                    q=query,
                    spaces="drive",
                    fields="nextPageToken, files(id, name, mimeType)",
                    pageToken=page_token,
                    **list_options,
                )
                .execute()
            )

            all_files.extend(response.get("files", []))
            page_token = response.get("nextPageToken")
            if page_token is None:
                return all_files

    def get_or_create_subfolder(self, name: str) -> str:
        """Returns a direct child folder with this name, creating it if needed."""
        matching_folders = [
            item
            for item in self.get_folder_contents()
            if item.get("name") == name
            and item.get("mimeType") == "application/vnd.google-apps.folder"
        ]
        if len(matching_folders) > 1:
            raise ValueError(
                f"Multiple Google Drive subfolders named {name!r} exist."
            )
        if matching_folders:
            return matching_folders[0]["id"]

        folder = (
            self._get_service()
            .files()
            .create(
                body={
                    "name": name,
                    "mimeType": "application/vnd.google-apps.folder",
                    "parents": [self.folder_id],
                },
                fields="id",
                supportsAllDrives=True,
            )
            .execute()
        )
        return folder["id"]

    def move_file(self, file_id: str, destination_folder_id: str) -> None:
        """Moves a Drive file into destination_folder_id."""
        service = self._get_service()
        metadata = (
            service.files()
            .get(fileId=file_id, fields="parents", supportsAllDrives=True)
            .execute()
        )
        parents = metadata.get("parents", [])
        if destination_folder_id in parents:
            return

        update_options: dict[str, str | bool] = {
            "fileId": file_id,
            "addParents": destination_folder_id,
            "supportsAllDrives": True,
            "fields": "id,parents",
        }
        if parents:
            update_options["removeParents"] = ",".join(parents)
        service.files().update(**update_options).execute()

    def download_file(self, file_id: str, destination_path: str) -> str:
        """Downloads a file from Google Drive to destination_path (thread-safe)."""
        service = self._get_service()

        parent_dir = os.path.dirname(destination_path)
        if parent_dir:
            os.makedirs(parent_dir, exist_ok=True)

        request = service.files().get_media(fileId=file_id, supportsAllDrives=True)

        with io.FileIO(destination_path, "wb") as fh:
            downloader = MediaIoBaseDownload(fh, request)
            done = False
            while not done:
                _, done = downloader.next_chunk()

        return destination_path
