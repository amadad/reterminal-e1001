import json
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from reterminal.family.schoolwork import read_schoolwork
from reterminal.providers import FeedManifest, build_providers
from reterminal.render.schoolwork import render_schoolwork


def test_schoolwork_uses_school_time_and_keeps_submission_flags_separate(tmp_path):
    day = date(2026, 11, 23)
    base = {"courseName": "Science", "dueDate": "2026-11-24T04:59:00Z"}
    assignments = [
        {**base, "assignmentName": "Project"},
        {**base, "assignmentName": "Unit quiz", "scorePoints": 0, "totalPoints": 10},
        {**base, "assignmentName": "Quiz review guide", "scorePoints": 4, "totalPoints": 5},
        {**base, "assignmentName": "Withdrawn", "dropped": True},
    ]
    (tmp_path / f"school-infinite-campus-assignments-{day}.json").write_text(json.dumps(assignments))
    classroom = {"queues": {"missing": [{"title": "Project", "className": "Science"}]}}
    (tmp_path / f"school-google-classroom-{day}.json").write_text(json.dumps(classroom))
    zone = ZoneInfo("America/New_York")
    report = read_schoolwork(tmp_path, today=day, timezone=zone)
    assert [(r.title, r.detail) for r in report.due] == [("Project", "Mon 23")]
    assert [(r.title, r.detail) for r in report.assessments] == [("Unit quiz", "0/10")]
    assert [r.title for r in report.classroom_flags] == ["Project"]
    assert render_schoolwork(report, day).size == (800, 480)
    expired = read_schoolwork(tmp_path, today=day + timedelta(days=6), timezone=zone)
    assert expired.campus_date == day and not expired.due and not expired.classroom_flags


def test_schoolwork_renders_when_only_one_source_is_available(tmp_path):
    day = date.today()
    (tmp_path / f"school-infinite-campus-assignments-{day}.json").write_text("[]")
    (tmp_path / f"school-google-classroom-{day}.json").write_text('{"error": "forbidden"}')
    entry = {"type": "schoolwork", "path": str(tmp_path), "timezone": "UTC", "slot": 3}
    scene, = build_providers(FeedManifest.from_dict({"providers": [entry]}))[0].fetch()
    assert scene.preferred_slot == 3 and scene.prerendered.mode == "1"
    report = read_schoolwork(tmp_path, today=day, timezone=ZoneInfo("UTC"))
    assert report.campus_date == day and report.classroom_date is None


def test_school_summary_keeps_independent_source_dates_and_zero_score(tmp_path):
    from reterminal.family.school_summary import school_summary

    old = date(2026, 11, 1)
    day = date(2026, 11, 23)
    grades = tmp_path / "grades.json"
    grades.write_text(json.dumps({
        "checked_on": str(old), "term": "Q2", "ends_on": "2027-01-28", "previous_term":"Q1",
        "courses":[{"course":"Science", "mark":None,"previous_mark":"B+"}]}))
    (tmp_path / f"student-infinite-campus-assignments-{day}.json").write_text(json.dumps([{
        "courseName":"Science","assignmentName":"Unit quiz","dueDate":str(day),
        "scorePoints":0,"totalPoints":5}]))
    result = school_summary(grades, tmp_path, day, ZoneInfo("America/New_York"))
    assert result["grades"]["status"] == "stale"
    assert result["assignments"]["status"] == "current"
    assert result["classroom"]["status"] == "unavailable"
    quiz, = result["assignments"]["recent_scores"]
    assert quiz["detail"] == "0/5" and quiz["due_on"] == str(day)
