"""Zenodo access on top of Nipoppy's ``ZenodoAPI``.

``ZenodoClient`` adds only what ``ZenodoAPI`` lacks; it is meant to move into
Nipoppy. The helpers read Nipoppy's keywords and other fields from a record as
served by ``/api/records`` (Zenodo's default JSON serialization).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import httpx
from nipoppy.zenodo_api import ZenodoAPI, ZenodoAPIError

NIPOPPY_KEYWORD = "Nipoppy"
NIPOPPY_COMMUNITY = "nipoppy"

# Largest page size Zenodo accepts for unauthenticated searches.
MAX_PAGE_SIZE = 25

# Keyword prefixes written by ``nipoppy pipeline upload``. Some early records
# were uploaded with the misspelled "pipeline_tipe".
_KEYWORD_ALIASES = {"pipeline_tipe": "pipeline_type"}

# Longest wait for the rate limit to reset, in seconds.
_MAX_RATE_LIMIT_WAIT = 60.0


class ZenodoClient(ZenodoAPI):
    """``ZenodoAPI`` with full searches and public access to whole records.

    It waits for Zenodo's rate limit to reset when fewer than
    ``rate_limit_margin`` requests are left.
    """

    def __init__(self, *args: Any, rate_limit_margin: int = 2, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self.rate_limit_margin = rate_limit_margin
        self.client.event_hooks["response"].append(self._wait_for_rate_limit)

    def _wait_for_rate_limit(self, response: httpx.Response) -> None:
        remaining = response.headers.get("x-ratelimit-remaining")
        reset = response.headers.get("x-ratelimit-reset")
        if remaining is None or reset is None:
            return
        if int(remaining) >= self.rate_limit_margin:
            return
        wait = min(max(float(reset) - time.time(), 0.0) + 1, _MAX_RATE_LIMIT_WAIT)
        self.logger.info(f"Zenodo rate limit reached, waiting {wait:.0f} s")
        time.sleep(wait)

    def get_record(self, record_id: str) -> dict:
        """Get the complete JSON of a Zenodo record.

        It includes the files with their checksums, the DOI, the concept id
        (``conceptrecid``), the communities and the owners.
        """
        return self._get_record(record_id)

    def search_all_records(
        self,
        query: str = "",
        keywords: list[str] | None = None,
        community_id: str | None = None,
        all_versions: bool = True,
        size: int = MAX_PAGE_SIZE,
    ) -> list[dict]:
        """Search Zenodo and return the records on every page of results.

        Parameters
        ----------
        query : str
            Search query, combined with ``keywords``.
        keywords : list[str] | None
            Keywords (Zenodo subjects) that every record must have.
        community_id : str | None
            Community slug or id to search in.
        all_versions : bool
            Return every version of each record, not only the latest.
        size : int
            Number of records per page.

        Returns
        -------
        list[dict]
            Records, oldest first, each in the same format as ``get_record``.

        Raises
        ------
        ZenodoAPIError
            A request failed, or the pages didn't add up to the reported total.
        """
        if size < 1:
            raise ValueError(f"size must be greater than 0, got {size}.")
        terms = [query] if query else []
        terms += [
            f'metadata.subjects.subject:"{keyword}"' for keyword in keywords or []
        ]
        full_query = " AND ".join(terms)
        self.logger.debug(f'Using Zenodo query string: "{full_query}"')

        # Oldest first, so that records published during the search are added
        # to the last page instead of shifting earlier pages.
        params: dict[str, Any] = {"q": full_query, "size": size, "sort": "oldest"}
        if all_versions:
            params["allversions"] = "true"

        records: dict[str, dict] = {}
        page = 1
        while True:
            response = self.client.get(
                self._get_api_endpoint(community_id), params={**params, "page": page}
            )
            if response.status_code != 200:
                raise ZenodoAPIError(
                    f"Failed to search records (page {page}): {response.text}"
                )
            hits = response.json()["hits"]
            for hit in hits["hits"]:
                records[str(hit["id"])] = hit
            if not hits["hits"] or page * size >= hits["total"]:
                break
            page += 1

        if len(records) != hits["total"]:
            raise ZenodoAPIError(
                f"Search returned {len(records)} records, expected {hits['total']}"
            )
        return sorted(records.values(), key=lambda record: int(record["id"]))


@dataclass(frozen=True)
class PipelineKeywords:
    """Pipeline keywords of a Nipoppy record; None when a keyword is missing."""

    pipeline_type: str | None
    pipeline_name: str | None
    pipeline_version: str | None
    schema_version: str | None


def get_keywords(record: dict) -> list[str]:
    """Return the keywords of a Zenodo record."""
    return list(record.get("metadata", {}).get("keywords", []))


def is_nipoppy_record(record: dict) -> bool:
    """Return whether a Zenodo record has the Nipoppy keyword."""
    return NIPOPPY_KEYWORD in get_keywords(record)


def get_pipeline_keywords(record: dict) -> PipelineKeywords:
    """Read the ``<name>:<value>`` pipeline keywords of a Zenodo record."""
    values: dict[str, str] = {}
    for keyword in get_keywords(record):
        name, sep, value = keyword.partition(":")
        if sep:
            values.setdefault(_KEYWORD_ALIASES.get(name, name), value)
    return PipelineKeywords(
        pipeline_type=values.get("pipeline_type"),
        pipeline_name=values.get("pipeline_name"),
        pipeline_version=values.get("pipeline_version"),
        schema_version=values.get("schema_version"),
    )


def get_communities(record: dict) -> list[str]:
    """Return the slugs of the communities a Zenodo record is in."""
    return [
        community["id"]
        for community in record.get("metadata", {}).get("communities", [])
    ]


def get_file_checksums(record: dict) -> dict[str, tuple[int, str]]:
    """Return the size and MD5 checksum of each file of a record, by file name."""
    return {
        file["key"]: (int(file["size"]), file["checksum"].removeprefix("md5:"))
        for file in record.get("files", [])
    }
