"""Test the optional monitor's tracker updates and dashboard generation."""

from types import SimpleNamespace
from unittest.mock import Mock

from homeassistant.core import is_callback

from extras.wifi_stability.custom_components.wifi_stability import sensor
from extras.wifi_stability.custom_components.wifi_stability.dashboard import build_dashboard


def test_tracker_event_filter_is_ha_callback():
    """Home Assistant rejects an event filter that is not marked as a callback."""
    assert is_callback(sensor._is_tracker_change)
    assert sensor._is_tracker_change({"entity_id": "device_tracker.test"})
    assert not sensor._is_tracker_change({"entity_id": "sensor.test"})


def test_tracker_discovery_roaming_and_offline(monkeypatch, tmp_path):
    """Roaming requires an observed AP change while a client remains online."""
    mac, new_mac, wired_mac = ("00:01:02:03:04:" + suffix for suffix in ("05", "06", "07"))
    clock = 1_800_000_000
    monkeypatch.setattr(sensor, "time", lambda: clock)

    def tracker(mac_address, ap, signal, state="home", band="5G"):
        return SimpleNamespace(
            entity_id="device_tracker.client_" + mac_address.replace(":", ""),
            name=mac_address,
            state=state,
            attributes={"mac": mac_address, "signal": signal, "ap_name": ap, "band": band,
                        "ip": "192.0.2.1"},
        )

    hass = Mock()
    hass.config.path.return_value = str(tmp_path / "dashboard.yaml")
    registry = Mock()
    registry.async_get.return_value.platform = "tplink_router"
    monkeypatch.setattr(sensor.entity_registry, "async_get", lambda hass: registry)
    monitor = sensor.Monitor(hass, Mock(), {}, Mock())
    monitor.schedule_dashboard = Mock()

    hass.states.async_all.return_value = [
        tracker(mac, "AP1", -68), tracker(wired_mac, None, None, band=None),
    ]
    monitor.scan()
    assert set(monitor.clients) == {mac}
    assert monitor.metrics[mac].unique_id == mac
    assert monitor.metrics[mac].native_value == -68

    clock += 60
    hass.states.async_all.return_value = [
        tracker(mac, "AP2", -48), tracker(new_mac, "AP2", -60),
    ]
    monitor.scan()
    assert set(monitor.clients) == {mac, new_mac}
    assert monitor.metrics[mac + "_roams"].native_value == 1
    assert monitor.metrics[mac + "_variation"].native_value == 20
    assert sorted(monitor.metrics[key].native_value for key in monitor.access_points) == [0, 2]

    hass.states.async_all.return_value = [tracker(mac, "AP2", -48, state="not_home")]
    monitor.scan()
    assert monitor.metrics[mac + "_link"].native_value == "offline"
    assert monitor.metrics[mac].native_value is None

    clock += 24 * 60 * 60
    hass.states.async_all.return_value = [tracker(mac, "AP1", -57)]
    monitor.scan()
    assert monitor.metrics["roams_24h"].native_value == 0
    assert monitor.metrics[mac + "_roams"].native_value == 1
    assert monitor.metrics[mac + "_variation"].native_value is None


def test_dashboard_builds_three_signal_windows_for_each_client():
    clients = [
        {
            "mac": "00:01:02:03:04:" + suffix,
            "name": "Client",
            "signal": f"sensor.client_{suffix}",
            "details": [f"sensor.client_{suffix}_{key}" for key in ("link", "range", "roams")],
        }
        for suffix in ("05", "06")
    ]
    dashboard = build_dashboard(clients, [], [])
    overview, *device_views = dashboard["views"]
    assert len(overview["cards"]) == len(device_views) == len(clients)
    for client, view in zip(clients, device_views, strict=True):
        signal_windows = [
            card["hours_to_show"] for card in view["cards"]
            if card["type"] == "history-graph" and card["entities"] == [client["signal"]]
        ]
        assert signal_windows == [24, 168, 720]
        assert view["subview"] is True
