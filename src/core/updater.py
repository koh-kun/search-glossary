"""
Update checking for SearchGlossary.

Asks GitHub whether there is a newer app or newer glossaries, and downloads
glossaries into the user data dir.

Everything here waits on the network, so main.py runs it on a background
thread. For that reason nothing in this file may touch the UI.
"""

import json
import logging

import requests

from core.glossary import (
    INSTALLED_MANIFEST, UNKNOWN_VERSION, read_json, user_data_dir, version_tuple,
)

logger = logging.getLogger(__name__)

APP_RELEASE_URL = "https://github.com/koh-kun/search-glossary/releases/latest"
GLOSSARY_MANIFEST_URL = (
    "https://raw.githubusercontent.com/koh-kun/search-glossary/main/"
    "glossaries/glossary-versions.json"
)


class UpdateManager:
    """Checks for updates and downloads glossaries."""

    def __init__(self, current_version):
        self.current_version = current_version   # the running app, e.g. "1.1.0"
        self.glossaries_dir = user_data_dir() / "glossaries"
        self.installed_versions_file = user_data_dir() / INSTALLED_MANIFEST
        self.glossaries_dir.mkdir(parents=True, exist_ok=True)

    def check_for_updates(self, versions_in_use):
        """Check both the app and the glossaries. Returns (app_update, csv_updates)."""
        return self.check_for_app_update(), self.check_for_csv_updates(versions_in_use)

    def check_for_app_update(self):
        """
        Check whether GitHub has a newer release than the running app.

        GitHub's ".../releases/latest" page redirects to the newest release,
        e.g. ".../releases/tag/v1.0.2". We read where it points without
        following it. That means there's no version file to keep in sync,
        and only releases that actually finished building are reported.

        Returns {"version": "1.0.2", "url": <release page>} if there is a
        newer release, otherwise None.
        """
        try:
            response = requests.head(
                APP_RELEASE_URL, allow_redirects=False, timeout=10
            )
        except requests.RequestException as e:
            logger.error("Failed to check for app updates: %s", e)
            return None

        release_url = response.headers.get("Location", "")
        if "/releases/tag/" not in release_url:
            # No releases yet, or GitHub answered unexpectedly.
            # Not worth bothering the user about.
            logger.warning("No latest release found at %s", APP_RELEASE_URL)
            return None

        latest = release_url.rsplit("/", 1)[-1].lstrip("vV")   # "v1.0.2" -> "1.0.2"
        if version_tuple(latest) > version_tuple(self.current_version):
            return {"version": latest, "url": release_url}
        return None

    def check_for_csv_updates(self, versions_in_use):
        """
        Find glossaries that are older than GitHub's copy.

        versions_in_use maps filename -> the version the app has loaded, e.g.
        {"Ja_En_Glossary.csv": "1.0.9"}. It doesn't matter whether that copy
        was downloaded or came with the app, so a fresh install isn't asked
        to download glossaries it already has.

        Returns the outdated ones' entries from glossary-versions.json, keyed
        by filename.
        """
        try:
            response = requests.get(GLOSSARY_MANIFEST_URL, timeout=10)
            response.raise_for_status()
            remote = response.json()
        except requests.RequestException as e:   # includes malformed JSON
            logger.error("Failed to check for glossary updates: %s", e)
            return {}

        updates = {}
        for filename, version in versions_in_use.items():
            info = remote.get(filename, {})
            remote_version = info.get("version", UNKNOWN_VERSION)
            if version_tuple(remote_version) > version_tuple(version):
                updates[filename] = info
        return updates

    def download_csv_updates(self, updates):
        """
        Download glossaries into the user data dir.

        Returns the filenames that succeeded. One failure doesn't stop the rest.
        """
        updated_files = []
        for filename, info in updates.items():
            try:
                response = requests.get(info["download_url"], timeout=30)
                response.raise_for_status()
                (self.glossaries_dir / filename).write_bytes(response.content)
                self._record_installed_version(filename, info.get("version", "1.0.0"))
            except KeyError:
                logger.error("No download URL for %s", filename)
            except (requests.RequestException, OSError) as e:
                logger.error("Failed to update %s: %s", filename, e)
            else:
                logger.info("Updated %s", filename)
                updated_files.append(filename)
        return updated_files

    def _record_installed_version(self, filename, version):
        """Note which version we now have, for the next check to compare against."""
        installed = read_json(self.installed_versions_file)
        installed[filename] = version
        with open(self.installed_versions_file, "w", encoding="utf-8") as f:
            json.dump(installed, f, indent=2)
