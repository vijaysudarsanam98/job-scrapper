from pathlib import Path

import pytest

from app.collectors.board_imports import (
    CutshortImportCollector,
    HiristImportCollector,
    InstahyreImportCollector,
    WellfoundImportCollector,
    YCJobsImportCollector,
)
from app.schemas.job import JobSource


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("collector_type", "source"),
    [
        (WellfoundImportCollector, JobSource.WELLFOUND),
        (YCJobsImportCollector, JobSource.YC_JOBS),
        (InstahyreImportCollector, JobSource.INSTAHYRE),
        (CutshortImportCollector, JobSource.CUTSHORT),
        (HiristImportCollector, JobSource.HIRIST),
    ],
)
async def test_public_board_export_adapters_accept_common_columns(
    tmp_path: Path, collector_type: type, source: JobSource
) -> None:
    export = tmp_path / f"{source.value}.csv"
    export.write_text(
        "Position,Employer,City,Link,Summary,Date Posted\n"
        f"GenAI Engineer,Example AI,Bengaluru,https://example.test/{source.value}/1,"
        "Build RAG systems,2026-08-15\n",
        encoding="utf-8",
    )

    batch = await collector_type().collect(export)

    assert len(batch.jobs) == 1
    assert batch.jobs[0].source is source
    assert batch.jobs[0].title == "GenAI Engineer"
    assert batch.jobs[0].company == "Example AI"
