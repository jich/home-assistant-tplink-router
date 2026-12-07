"""Record Wi-Fi stability from the existing TP-Link Router trackers."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re
from datetime import timedelta
from statistics import mean
from time import time

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED, EVENT_STATE_CHANGED
from homeassistant.core import callback
from homeassistant.helpers import entity_registry
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.helpers.storage import Store

from .dashboard import build_dashboard

DOMAIN = "wifi_stability"
SOURCE = "tplink_router"
WINDOW = 24 * 60
FILE_NAME = "wifi_stability_dashboard.yaml"


@callback
def _is_tracker_change(data):
    return data["entity_id"].startswith("device_tracker.")


def _normalized_mac(value):
    raw = re.sub(r"[:-]", "", str(value or "")).lower()
    if re.fullmatch(r"[0-9a-f]{12}", raw):
        return ":".join(raw[i:i + 2] for i in range(0, 12, 2))
    return None


def _signal(value):
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return round(result, 2) if math.isfinite(result) and result < 0 else None


def _write_dashboard(path, config):
    contents = json.dumps(config, ensure_ascii=False, indent=2) + "\n"
    if path.is_file() and path.read_text(encoding="utf-8") == contents:
        return
    staged = path.with_suffix(".new")
    staged.write_text(contents, encoding="utf-8")
    staged.replace(path)


async def async_setup_platform(hass, config, async_add_entities, discovery_info=None):
    store = Store(hass, 1, DOMAIN)
    saved = await store.async_load() or {}
    Monitor(hass, store, saved, async_add_entities).start()


class Metric(SensorEntity):
    """An event-driven RSSI, link, variability, roam or load sensor."""

    _attr_should_poll = False
    _unrecorded_attributes = frozenset({"source_tracker"})

    def __init__(self, key, name, on_added, state_class=None, unit=None, device_class=None):
        self._attr_unique_id = key
        self.entity_id = f"sensor.wifi_stability_{key.replace(':', '')}"
        self._attr_name = name
        self._attr_native_value = None
        self._attr_state_class = state_class
        self._attr_native_unit_of_measurement = unit
        self._attr_device_class = device_class
        self.on_added = on_added
        self.ready = False

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.ready = True
        self.on_added()

    @callback
    def update(self, value, attrs):
        if value == self.native_value and attrs == self.extra_state_attributes:
            return
        self._attr_native_value = value
        self._attr_extra_state_attributes = attrs
        if self.ready:
            self.async_write_ha_state()


class Monitor:
    """Discover clients and calculate windowed metrics without polling the router."""

    def __init__(self, hass, store, saved, add_entities):
        self.hass = hass
        self.store = store
        self.registry = entity_registry.async_get(hass)
        self.add_entities = add_entities
        self.clients = saved.get("clients", {})
        self.access_points = saved.get("access_points", {})
        self.metrics = {}
        self.previous_aps = {}
        self.cancel_scan = None
        self.cancel_dashboard = None
        self.dashboard_path = Path(hass.config.path(FILE_NAME))

    @callback
    def start(self):
        self.hass.bus.async_listen(
            EVENT_STATE_CHANGED,
            self.schedule_scan,
            event_filter=_is_tracker_change,
        )
        self.hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, self.scan)
        async_track_time_interval(self.hass, self.scan, timedelta(minutes=1))
        self.scan()

    @callback
    def schedule_scan(self, _event):
        if self.cancel_scan is None:
            self.cancel_scan = async_call_later(self.hass, 1, self.run_scheduled_scan)

    @callback
    def run_scheduled_scan(self, _now):
        self.cancel_scan = None
        self.scan()

    @callback
    def schedule_dashboard(self):
        if self.cancel_dashboard is None:
            self.cancel_dashboard = async_call_later(self.hass, 2, self.write_dashboard)

    async def write_dashboard(self, _now):
        self.cancel_dashboard = None
        clients = []
        for mac, client in self.clients.items():
            metric = self.metrics.get(mac)
            if metric is None or not metric.ready:
                continue
            clients.append({
                "name": client["name"],
                "mac": mac,
                "signal": metric.entity_id,
                "details": [
                    self.metrics[f"{mac}_{suffix}"].entity_id
                    for suffix in ("link", "variation", "roams")
                ],
            })
        dashboard = build_dashboard(
            clients,
            [self.metrics[key].entity_id for key in ("online", "roams_24h", "mean_variation")],
            [self.metrics[key].entity_id for key in sorted(self.access_points)],
        )
        await self.hass.async_add_executor_job(_write_dashboard, self.dashboard_path, dashboard)

    @callback
    def metric(self, key, name, value, attrs=None, *, state_class=None, unit=None, device_class=None):
        entity = self.metrics.get(key)
        if entity is None:
            entity = Metric(key, name, self.schedule_dashboard, state_class, unit, device_class)
            entity.update(value, attrs)
            self.metrics[key] = entity
            self.add_entities([entity])
        else:
            entity.update(value, attrs)

    @callback
    def scan(self, _event=None):
        minute = int(time() // 60)
        links = {}
        for state in self.hass.states.async_all("device_tracker"):
            entry = self.registry.async_get(state.entity_id)
            if entry is None or entry.platform != SOURCE:
                continue
            attrs = state.attributes
            mac = _normalized_mac(attrs.get("mac"))
            if mac is None:
                continue
            signal = _signal(attrs.get("signal"))
            wireless = signal is not None or attrs.get("band") in {"2G", "5G", "6G"}
            if not wireless and mac not in self.clients:
                continue
            score = (state.state == "home", signal is not None)
            if mac not in links or score > links[mac][0]:
                links[mac] = (score, state, signal)

        loads = {}
        online = roams_24h = 0
        variations = []
        discovered = False
        for mac, (_, state, _) in links.items():
            label = state.name
            if mac not in self.clients:
                self.clients[mac] = {
                    "name": label, "samples": [], "roams": [], "total_roams": 0,
                }
                discovered = True
            elif label != self.clients[mac]["name"]:
                self.clients[mac]["name"] = label
                discovered = True

        for mac, client in self.clients.items():
            _, state, signal = links.get(mac, (None, None, None))
            attrs = state.attributes if state else {}
            link = "unknown"
            if state and not attrs.get("restored"):
                if state.state == "home":
                    link = "online"
                elif state.state not in {"unknown", "unavailable"}:
                    link = "offline"
                for key in ("ap_name", "band", "ip"):
                    if attrs.get(key):
                        client[key] = str(attrs[key])
            current_ap = attrs.get("ap_name") if link == "online" else None
            previous = self.previous_aps.pop(mac, None)
            if current_ap:
                self.previous_aps[mac] = current_ap
                if previous and previous != current_ap:
                    client["total_roams"] += 1
                    client["roams"].append(minute)
                    client["last_roam"] = {"from": previous, "to": current_ap}
                ap_key = "ap_" + hashlib.sha256(str(current_ap).encode()).hexdigest()[:16]
                self.access_points[ap_key] = str(current_ap)
                loads[ap_key] = loads.get(ap_key, 0) + 1

            if link != "online":
                signal = None
            else:
                online += 1
            samples = client["samples"]
            if signal is not None:
                if samples and samples[-1][0] == minute:
                    samples[-1][1] = min(samples[-1][1], signal)
                    samples[-1][2] = max(samples[-1][2], signal)
                else:
                    samples.append([minute, signal, signal])
            samples = [row for row in samples if minute - WINDOW < row[0] <= minute]
            client["samples"] = samples
            client["roams"] = [event for event in client["roams"] if minute - WINDOW < event <= minute]
            variation = None
            if len(samples) >= 2:
                variation = round(max(row[2] for row in samples) - min(row[1] for row in samples), 2)
                variations.append(variation)
            count = len(client["roams"])
            roams_24h += count
            details = {
                "mac": mac,
                "online_status": link,
                "ap_name": client.get("ap_name"),
                "band": client.get("band"),
                "ip_address": client.get("ip"),
                "source_tracker": state.entity_id if state else None,
            }
            name = client["name"]
            self.metric(mac, f"{name} RSSI", signal, details,
                        state_class=SensorStateClass.MEASUREMENT,
                        unit="dBm",
                        device_class=SensorDeviceClass.SIGNAL_STRENGTH)
            self.metric(f"{mac}_link", f"{name} 连接状态", link, details)
            self.metric(f"{mac}_variation", f"{name} RSSI 波动幅度（24 小时）", variation,
                        state_class=SensorStateClass.MEASUREMENT, unit="dB")
            self.metric(f"{mac}_roams", f"{name} AP 漫游累计", client["total_roams"],
                        {"roams_24h": count, "last_roam": client.get("last_roam")},
                        state_class=SensorStateClass.TOTAL_INCREASING)

        measured = SensorStateClass.MEASUREMENT
        coverage = any(state.state not in {"unknown", "unavailable"} for _, state, _ in links.values())
        self.metric("online", "Wi-Fi 在线设备数", online if coverage else None,
                    state_class=measured)
        self.metric("roams_24h", "Wi-Fi AP 漫游次数（24 小时）", roams_24h, state_class=measured)
        self.metric("mean_variation", "Wi-Fi 平均 RSSI 波动幅度（24 小时）",
                    round(mean(variations), 2) if variations else None,
                    state_class=measured, unit="dB")
        for key, label in self.access_points.items():
            self.metric(key, f"{label} 在线 Wi-Fi 设备数", loads.get(key, 0) if coverage else None,
                        {"ap_name": label}, state_class=measured)

        self.store.async_delay_save(self.snapshot, 5)
        if discovered:
            self.schedule_dashboard()

    @callback
    def snapshot(self):
        return {"clients": self.clients, "access_points": self.access_points}
