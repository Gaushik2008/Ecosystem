import pytest
from jarvis_hub.jarvis_health import snapshot, alerts

def test_snapshot(tmp_path):
    report = snapshot(tmp_path)
    assert report["timestamp"] > 0
    assert report["disk"]["total_bytes"] > 0
    assert 0 <= report["disk"]["used_percent"] <= 100

def test_alerts():
    report = {"memory": {"used_percent": 90}, "disk": {"used_percent": 89}}
    assert alerts(report) == [{"metric": "memory", "used_percent": 90, "threshold": 90}]

def test_unavailable():
    assert alerts({"memory": None, "disk": {"used_percent": None}}) == []

@pytest.mark.parametrize("threshold", [0, -1, 101, float("nan")])
def test_invalid_threshold(threshold):
    with pytest.raises(ValueError):
        alerts({}, threshold)
