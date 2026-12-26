"""data.go.kr (공공데이터포털), South Korea's national open-data portal: file datasets.

NOT a uv inline script -- a regular importable module.

A 파일데이터 page (`/data/{pk}/fileData.do`) names its current file by a
`uddi:` id inside a script call, and the download is two more steps: a JSON
endpoint turns the id into an attachment number (`atchFileId`), and a second
one serves the attachment.  All three change with every upload, so they are
read from the page each time rather than pinned.

The host answers a client without a browser's user agent with 403, and resets
a connection now and then; `get_with_retry` rides that out.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from shared.ingest import UpstreamUnavailable, get_json_with_retry, get_with_retry

HOST = "https://www.data.go.kr"
HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64)"}
# Korea Standard Time; the portal's dates are local calendar days.
KST = timezone(timedelta(hours=9))

_MODIFIED = re.compile(r'"dateModified"\s*:\s*"(\d{4})-(\d{2})-(\d{2})"')


@dataclass(frozen=True)
class FileDataset:
    """One 파일데이터 dataset, addressed by its public number."""

    public_id: str

    @property
    def page_url(self) -> str:
        return f"{HOST}/data/{self.public_id}/fileData.do"


def _page(dataset: FileDataset) -> str:
    text = get_with_retry(dataset.page_url, timeout=60, headers=HEADERS).text
    if "fn_fileDataDown" not in text:
        raise UpstreamUnavailable(f"{dataset.page_url} is not the dataset page")
    return text


def modified_at(dataset: FileDataset) -> datetime:
    """The page's 수정일 (`dateModified`), the start of that day in Korea."""
    match = _MODIFIED.search(_page(dataset))
    if match is None:
        raise RuntimeError(f"{dataset.page_url}: no dateModified in the page's metadata")
    return datetime(*map(int, match.groups()), tzinfo=KST).astimezone(timezone.utc)


def download(dataset: FileDataset) -> bytes:
    """The dataset's current file."""
    found = re.search(rf"fn_fileDataDown\('{dataset.public_id}',\s*'(uddi:[^']+)'", _page(dataset))
    if found is None:
        raise RuntimeError(f"{dataset.page_url}: no file on the page")
    answer = get_json_with_retry(
        f"{HOST}/tcs/dss/selectFileDataDownload.do",
        params={
            "publicDataPk": dataset.public_id,
            "publicDataDetailPk": found.group(1),
            "fileDetailSn": "1",
        },
        headers=HEADERS,
        timeout=60,
    )
    attachment = answer.get("atchFileId")
    if not attachment:
        raise RuntimeError(f"{dataset.page_url}: the download answer names no atchFileId")
    body = get_with_retry(
        f"{HOST}/cmm/cmm/fileDownload.do",
        params={"atchFileId": attachment, "fileDetailSn": "1", "dataNm": "file"},
        headers=HEADERS,
        timeout=300,
    ).content
    if body.lstrip()[:1] == b"<":
        raise UpstreamUnavailable(f"{dataset.page_url} served a page instead of its file")
    return body


def decode(body: bytes) -> str:
    """Korean government CSVs are cp949 or UTF-8, and nothing says which."""
    try:
        return body.decode("utf-8-sig")
    except UnicodeDecodeError:
        return body.decode("cp949")
