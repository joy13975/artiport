import io
import tarfile
import zipfile
from pathlib import Path

import pytest
import zstandard

from artiport.config import Settings
from artiport.store import Problem, Store


def package(files):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return output.getvalue()


@pytest.fixture
def library(tmp_path):
    now = [1_800_000_000.0]
    return Store(Settings(tmp_path), clock=lambda: now[0]), now


def test_publish_copy_and_revise_preserve_original_bytes_and_lineage(library):
    store, _ = library
    original = b"<h1>Sales</h1><script src='assets/chart.js'></script>"
    first = store.publish(
        "task-a",
        package({"index.html": original, "assets/chart.js": "document.title='chart'"}),
        "Report",
    )
    copied = store.copy("task-b", first["id"], 1)
    with pytest.raises(Problem) as denied:
        store.publish(
            "task-b", package({"index.html": "wrong"}), "Wrong", artifact_id=first["id"], expected=1
        )
    assert denied.value.status == 403
    updated = store.publish(
        "task-b",
        package({"index.html": "<h1>New charts</h1>"}),
        "New report",
        artifact_id=copied["id"],
        expected=1,
    )
    assert updated["latest"] == 2
    assert store.content(first["id"], 1, "index.html") == original
    assert store.content(copied["id"], 1, "index.html") == original
    assert store.content(copied["id"], 2, "index.html") == b"<h1>New charts</h1>"
    assert store.content(copied["id"], 1, "assets/chart.js") == b"document.title='chart'"
    ancestry = store.lineage(copied["id"])["ancestors"]
    assert [(a["id"], a["source_revision"]) for a in ancestry] == [(first["id"], 1)]


def test_stale_update_and_invalid_package_do_not_replace_working_revision(library):
    store, _ = library
    item = store.publish("owner", package({"index.html": "original"}), "Report")
    for content, expected, status in [
        ({"index.html": "stale"}, 0, 409),
        ({"../index.html": "escape"}, 1, 400),
        ({"asset.txt": "no page"}, 1, 400),
        ({"index.html": "page", "assets": "file", "assets/app.js": "script"}, 1, 400),
    ]:
        with pytest.raises(Problem) as rejected:
            store.publish(
                "owner", package(content), "Replacement", artifact_id=item["id"], expected=expected
            )
        assert rejected.value.status == status
        assert store.content(item["id"], 1, "index.html") == b"original"
    assert store.describe(item["id"])["latest"] == 1


def test_archive_revive_and_delete_preserve_then_expire_searchable_payload(library):
    store, now = library
    item = store.publish(
        "owner",
        package(
            {
                "index.html": "<h1>日本語 findings</h1><script>secretCode()</script>",
                "assets/data.json": '{"points":[1,2,3]}',
            }
        ),
        "Analysis",
    )
    now[0] += 8 * 86400
    store.gc()
    assert store.describe(item["id"])["state"] == "dormant"
    store.describe(item["id"])
    store.feed()
    now[0] += 23 * 86400
    store.gc()
    assert store.describe(item["id"])["state"] == "archived"
    assert store.listing("日本語")["total"] == 1
    assert store.listing("secretCode")["total"] == 0
    store.revive(item["id"], "owner")
    assert store.content(item["id"], 1, "assets/data.json") == b'{"points":[1,2,3]}'
    now[0] += 181 * 86400
    store.gc()
    assert store.describe(item["id"])["state"] == "deleted"
    assert store.listing("日本語")["total"] == 0
    assert all(
        not revision["search_text"]
        for event in store.feed()["items"]
        for revision in event["artifact"]["revisions"]
    )
    with pytest.raises(Problem) as expired:
        store.revive(item["id"], "owner")
    assert expired.value.status == 410


def test_manual_archive_stays_archived_and_delete_preserves_copies_and_lineage(library):
    store, now = library
    original = {"index.html": "distinctive searchable report", "assets/old.txt": "first revision"}
    first = store.publish(
        "owner",
        package(original),
        "Report",
        request_id="original-request",
    )
    copied = store.copy("other", first["id"])
    store.publish(
        "owner",
        package({"index.html": "revised searchable report", "assets/data.json": '{"version":2}'}),
        "Report",
        artifact_id=first["id"],
        expected=1,
    )
    store.pin(first["id"], "owner", True)
    archived = store.archive(first["id"], "owner")
    assert archived["state"] == "archived" and archived["last_used"] == first["last_used"]
    assert not (store.root / "payloads" / first["id"]).exists()
    store.pin(first["id"], "owner", False)
    store.gc()
    assert store.describe(first["id"])["state"] == "archived"
    store.revive(first["id"], "owner")
    assert store.content(first["id"], 1, "index.html") == b"distinctive searchable report"
    assert store.content(first["id"], 1, "assets/old.txt") == b"first revision"
    assert store.content(first["id"], 2, "index.html") == b"revised searchable report"
    assert store.content(first["id"], 2, "assets/data.json") == b'{"version":2}'
    store.archive(first["id"], "owner")
    tombstone = store.delete(first["id"], "owner")
    assert tombstone["state"] == "deleted"
    assert not (store.root / "archives" / f"{first['id']}.tar.zst").exists()
    assert store.content(copied["id"], 1, "index.html") == b"distinctive searchable report"
    assert store.lineage(copied["id"])["ancestors"][0]["id"] == first["id"]
    assert store.listing("distinctive")["total"] == 1
    assert all(
        not revision["search_text"]
        for event in store.feed()["items"]
        if event["artifact"]["id"] == first["id"]
        for revision in event["artifact"]["revisions"]
    )
    with pytest.raises(Problem) as expired:
        store.publish(
            "owner",
            package(original),
            "Report",
            request_id="original-request",
        )
    assert expired.value.status == 410
    now[0] += 181 * 86400
    store.gc()
    assert store.describe(first["id"])["state"] == "deleted"

    active = store.publish("owner", package({"index.html": "active secret"}), "Delete active")
    store.publish(
        "owner",
        package({"index.html": "new secret"}),
        "Delete active",
        artifact_id=active["id"],
        expected=1,
    )
    assert store.delete(active["id"], "owner")["state"] == "deleted"
    assert not (store.root / "payloads" / active["id"]).exists()
    assert store.listing("secret")["total"] == 0


def test_parent_expiry_does_not_break_copy_and_pin_prevents_collection(library):
    store, now = library
    first = store.publish("a", package({"index.html": "original"}), "Original")
    copy = store.copy("b", first["id"])
    store.pin(copy["id"], "b", True)
    now[0] += 181 * 86400
    store.gc()
    assert store.describe(first["id"])["state"] == "deleted"
    assert store.content(copy["id"], 1, "index.html") == b"original"
    assert store.lineage(copy["id"])["ancestors"][0]["id"] == first["id"]


def test_feed_pagination_and_reopened_storage_retain_content(library):
    store, _ = library
    items = [
        store.publish("a", package({"index.html": text}), text)
        for text in ("Alpha", "Beta", "Gamma")
    ]
    feed = store.feed(limit=2)
    assert len(feed["items"]) == 2 and feed["has_more"]
    following = store.feed(after=feed["cursor"], limit=2)
    assert [e["artifact"]["id"] for e in following["items"]] == [items[-1]["id"]]
    reopened = Store(store.settings)
    assert reopened.content(items[0]["id"], 1, "index.html") == b"Alpha"


def test_moving_origin_keeps_bytes_and_updates_change_feed_and_retry_links(library):
    store, _ = library
    payload = package({"index.html": "Original report"})
    item = store.publish("task", payload, "Report", request_id="first-publish")
    cursor = store.feed()["cursor"]
    moved = Store(Settings(store.root, origin="https://artiport.example"))
    changes = moved.feed(after=cursor)
    assert changes["items"][0]["artifact"]["url"] == f"https://artiport.example/a/{item['id']}/open"
    assert moved.content(item["id"], 1, "index.html") == b"Original report"
    retry = moved.publish("task", payload, "Report", request_id="first-publish")
    assert retry["url"] == changes["items"][0]["artifact"]["url"]


def test_copying_an_archived_revision_preserves_source_retention(library):
    store, now = library
    first = store.publish("a", package({"index.html": "original"}), "Report")
    store.publish(
        "a", package({"index.html": "second"}), "Report", artifact_id=first["id"], expected=1
    )
    now[0] += 31 * 86400
    store.gc()
    copied = store.copy("b", first["id"], 1)
    assert store.content(copied["id"], 1, "index.html") == b"original"
    source = store.describe(first["id"])
    assert source["state"] == "archived" and source["last_used"] == first["last_used"]
    assert copied["parent_revision"] == 1


def test_corrupted_archive_is_never_activated_or_copied(library):
    store, now = library
    first = store.publish("a", package({"index.html": "original"}), "Report")
    now[0] += 31 * 86400
    store.gc()
    archive_path = store.root / "archives" / f"{first['id']}.tar.zst"
    with tarfile.open(
        fileobj=io.BytesIO(
            zstandard.decompress(archive_path.read_bytes(), max_output_size=1024 * 1024)
        ),
        mode="r:",
    ) as archive:
        names = [m.name for m in archive if m.isfile()]
    content = io.BytesIO()
    with tarfile.open(fileobj=content, mode="w") as archive:
        changed = tarfile.TarInfo(names[0])
        changed.size = len(b"changed!")
        archive.addfile(changed, io.BytesIO(b"changed!"))
    archive_path.write_bytes(zstandard.compress(content.getvalue()))
    with pytest.raises(Problem, match="immutable revision hashes"):
        store.revive(first["id"], "a")
    assert store.describe(first["id"])["state"] == "archived"
    with pytest.raises(Problem, match="immutable revision hashes"):
        store.copy("b", first["id"])
    assert store.listing()["total"] == 1


def test_failed_publish_and_crash_leftovers_do_not_leave_uncollectable_bytes(library, monkeypatch):
    store, now = library
    replace = Path.replace

    def fail_manifest(path, target):
        if path.parent == store.root / "manifests":
            raise OSError("simulated full disk")
        return replace(path, target)

    with monkeypatch.context() as fault:
        fault.setattr(Path, "replace", fail_manifest)
        with pytest.raises(OSError, match="simulated full disk"):
            store.publish("a", package({"index.html": "sensitive report"}), "Report")
    assert store.listing()["total"] == 0
    assert not list((store.root / "payloads").rglob("index.html"))
    item = store.publish("a", package({"index.html": "original"}), "Report")
    orphan = store.root / "payloads" / item["id"] / "uncommitted-snapshot"
    orphan.mkdir()
    (orphan / "index.html").write_text("uncommitted secret")
    pending = store.root / "archives" / f"{item['id']}.tar.pending"
    pending.write_bytes(b"interrupted archive secret")
    reopened = Store(store.settings, clock=lambda: now[0])
    assert not orphan.exists() and not pending.exists()
    assert reopened.content(item["id"], 1, "index.html") == b"original"
    pending.write_bytes(b"interrupted archive secret")
    now[0] += 181 * 86400
    reopened.gc()
    assert not pending.exists()
    assert not (store.root / "payloads" / item["id"]).exists()
