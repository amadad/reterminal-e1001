import json
from datetime import date, timedelta

import pytest

from reterminal.family.grades import read_grades, export_grades
from reterminal.providers import FeedManifest, build_providers
from reterminal.render.grades import render_grades


def school_snapshot(day):
    def term(start, end, name, value):
        return {
            "termName": name,
            "startDate": start.isoformat(),
            "endDate": end.isoformat(),
            "courses": [
                {
                    "courseName": "Science",
                    "teacherDisplay": "PRIVATE",
                    "gradingTasks": [
                        {"taskName": "Final Grade", "score": "WRONG"},
                        {"taskName": "Quarter Grade", "progressPercent": value},
                    ],
                },
                {"courseName": "Art", "gradingTasks": []},
            ],
        }

    return [
        {
            "terms": [
                term(day - timedelta(days=80), day - timedelta(days=1), "Q1", 99),
                term(day, day + timedelta(days=89), "Q2", 0),
            ]
        }
    ]


def test_school_projection_uses_check_date_and_only_quarter_marks(tmp_path):
    day = date(2026, 11, 22)
    source = tmp_path / f"26-27-infinite-campus-grades-{day}.json"
    source.write_text(json.dumps(school_snapshot(day)))
    dest = tmp_path / "display.json"
    export_grades(tmp_path, dest)
    report = read_grades(dest)
    assert report == read_grades(tmp_path)
    assert report.term == "Q2" and report.checked_on == day
    assert [(c.course, c.mark) for c in report.courses] == [("Science", "0%"), ("Art", None)]
    assert "PRIVATE" not in dest.read_text() and "WRONG" not in dest.read_text()
    assert dest.stat().st_mode & 0o077 == 0
    previous = dest.read_bytes()
    source.write_text("{}")
    with pytest.raises(ValueError):
        export_grades(tmp_path, dest)
    assert previous == dest.read_bytes()


def test_newest_dated_file_wins_across_school_year_names(tmp_path):
    day = date(2026, 11, 22)
    for prefix, d in [("z-old", day - timedelta(days=3)), ("a-new", day)]:
        (tmp_path / f"{prefix}-infinite-campus-grades-{d}.json").write_text(
            json.dumps(school_snapshot(d))
        )
    assert read_grades(tmp_path).checked_on == day
    (scene,) = build_providers(
        FeedManifest.from_dict(
            {
                "providers": [
                    {"type": "grades", "path": str(tmp_path), "student": "Student", "slot": 2}
                ]
            }
        )
    )[0].fetch()
    assert scene.preferred_slot == 2 and scene.prerendered.size == (800, 480)
    assert render_grades(read_grades(tmp_path), "Student", today=day).mode == "1"


def test_previous_quarter_shows_only_posted_marks_and_joins_course_identity(tmp_path):
    day = date(2026, 11, 22)
    data = school_snapshot(day)
    previous, current = data[0]["terms"]
    previous["courses"][0].update(sectionID=70, courseName="Old name")
    previous["courses"][0]["gradingTasks"][1].update(score="B+", progressScore="A")
    current["courses"][0].update(sectionID=70, courseName="New name")
    previous["courses"][1]["gradingTasks"] = [{"taskName": "Quarter Grade", "progressScore": "C"}]
    previous["courses"].reverse()
    path = tmp_path / f"school-infinite-campus-grades-{day}.json"
    path.write_text(json.dumps(data))
    projected = tmp_path / "public-fields.json"
    report = export_grades(path, projected)
    assert read_grades(projected) == report
    assert report.previous_term == "Q1"
    assert [(c.course, c.previous_mark, c.mark) for c in report.courses] == [
        ("New name", "B+", "0%"), ("Art", None, None),
    ]
    assert "sectionID" not in projected.read_text()


def test_legacy_grade_projection_still_renders_without_prior_quarter(tmp_path):
    path = tmp_path / "old.json"
    path.write_text(json.dumps({"term": "Q1", "checked_on": "2026-09-21", "ends_on": "2026-11-06",
                                "courses": [{"course": "Art", "mark": "A"}]}))
    report = read_grades(path)
    assert report.previous_term is None
    assert report.courses[0].previous_mark is None
    assert render_grades(report, "Student", today=report.checked_on).size == (800, 480)


def test_health_uses_school_check_date_and_its_own_cadence(tmp_path, monkeypatch):
    from reterminal.app.live import _BitmapCache, _LiveRuntime
    from reterminal.diagnostics import run_doctor

    checked = date.today() - timedelta(days=3)
    source = tmp_path / f"school-infinite-campus-grades-{checked}.json"
    source.write_text(json.dumps(school_snapshot(checked)))
    manifest = tmp_path / "feed.json"
    manifest.write_text(
        json.dumps(
            {
                "providers": [
                    {"type": "grades", "student": "Student", "path": str(tmp_path), "slot": 2}
                ]
            }
        )
    )
    runtime = _LiveRuntime(manifest, _BitmapCache())
    monkeypatch.setattr("reterminal.diagnostics.settings.host", "")
    monkeypatch.setattr(
        "reterminal.diagnostics._get_json",
        lambda *args: {"delivery_status": "stored", "sources": runtime.source_status()},
    )
    (source_status,) = runtime.source_status()
    assert source_status["checked_on"] == checked.isoformat()
    assert not run_doctor(publisher_url="http://example.test").errors
    source.unlink()
    old = date.today() - timedelta(days=6)
    (tmp_path / f"school-infinite-campus-grades-{old}.json").write_text(
        json.dumps(school_snapshot(old))
    )
    assert any(
        "expired" in error for error in run_doctor(publisher_url="http://example.test").errors
    )
    source.write_text("{}")
    assert any(
        "invalid" in error for error in run_doctor(publisher_url="http://example.test").errors
    )


def test_projection_rejects_ambiguous_enrollments_and_out_of_term_check(tmp_path):
    checked = date(2026, 11, 22)
    source = tmp_path / f"school-infinite-campus-grades-{checked}.json"
    data = school_snapshot(checked)
    for invalid in (data * 2, school_snapshot(checked - timedelta(days=100))):
        source.write_text(json.dumps(invalid))
        with pytest.raises(ValueError, match="one quarter"):
            read_grades(source)


def test_partial_new_archive_keeps_last_good_marks_and_check_date(tmp_path):
    checked = date(2026, 11, 22)
    (tmp_path / f"school-infinite-campus-grades-{checked}.json").write_text(
        json.dumps(school_snapshot(checked))
    )
    (tmp_path / "school-infinite-campus-grades-2026-11-25.json").write_text("[")
    assert read_grades(tmp_path, last_good=True).checked_on == checked
    with pytest.raises(ValueError):
        read_grades(tmp_path)
