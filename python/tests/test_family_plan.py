import json
from datetime import date, timedelta

from reterminal.providers.family_plan import FamilyPlanProvider
from reterminal.render.kitchen import render_notice


def test_expired_and_missing_comparisons_show_distinct_notices(tmp_path):
    path = tmp_path / "comparison.json"
    provider = FamilyPlanProvider({"path": str(path)})
    missing = provider.fetch()[0].prerendered
    path.write_text(json.dumps({"day": str(date.today() - timedelta(days=1))}))
    expired = provider.fetch()[0].prerendered
    assert (
        missing.tobytes() == render_notice("Family outings", "Search results unavailable").tobytes()
    )
    assert expired.mode == "1" and expired.size == (800, 480)
    assert expired.tobytes() != missing.tobytes()
