import io
import os
import threading
import tomllib
from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaIoBaseDownload


class GDriveHelper:

    # Changed from drive.metadata.readonly so we can download file contents
    SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]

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

    def get_folder_contents(self) -> list[dict[str, str]]:
        """Returns all files and subfolders inside the configured Google Drive folder."""
        service = self._get_service()
        try:
            folder = (
                service.files()
                .get(
                    fileId=self.folder_id,
                    fields="id,driveId",
                    supportsAllDrives=True,
                )
                .execute()
            )
        except HttpError as error:
            if error.resp.status != 404:
                raise
            raise PermissionError(
                f"Google Drive folder {self.folder_id!r} was not found or is not "
                f"shared with service account {self.service_account_email!r}."
            ) from error

        query = f"'{self.folder_id}' in parents and trashed = false"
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
