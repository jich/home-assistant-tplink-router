"""Build the native Lovelace Wi-Fi Stability Monitor dashboard."""
from urllib.parse import quote

TITLE = "Wi-Fi Stability Monitor"
PATH = "wifi-stability"


def build_dashboard(clients, network_entities, access_points):
    """Build overview and device subviews from registered entity IDs."""
    overview = {
        "title": "全屋概览",
        "path": "overview",
        "icon": "mdi:wifi",
        "cards": [],
    }
    cards = overview["cards"]
    if network_entities:
        cards.append({"type": "entities", "title": "网络稳定性", "entities": network_entities})
        cards.append({"type": "history-graph", "title": "漫游和信号波动（7 天）",
                      "hours_to_show": 168, "entities": network_entities[1:]})
    if access_points:
        cards.append({"type": "history-graph", "title": "AP 在线设备数（24 小时）",
                      "hours_to_show": 24, "entities": access_points})
    if not clients:
        cards.append({"type": "markdown", "content": "等待 TP-Link Router 上报无线设备。"})
    views = [overview]
    for client in sorted(clients, key=lambda item: (item["name"].casefold(), item["mac"])):
        name = client["name"]
        path = "device-" + client["mac"].replace(":", "")
        cards.append({"type": "tile", "name": name, "entity": client["signal"],
                      "tap_action": {"action": "navigate",
                                     "navigation_path": f"/{PATH}/{quote(path)}"}})
        details = client.get("details", [])
        rows = [client["signal"], *details]
        graphs = []
        if details:
            rows += [
                {"type": "attribute", "entity": details[0], "attribute": key, "name": label}
                for key, label in (("ap_name", "AP"), ("band", "频段"), ("ip_address", "IP 地址"))
            ]
            rows.append({"type": "attribute", "entity": details[2],
                         "attribute": "roams_24h", "name": "24 小时 AP 漫游次数"})
            graphs.append({"type": "history-graph", "title": "在线状态 · 24 小时",
                           "hours_to_show": 24, "entities": [details[0]]})
        detail = {"type": "entities", "title": "连接状态", "entities": rows}
        graphs += [
            {"type": "history-graph", "title": title, "hours_to_show": hours,
             "entities": [client["signal"]]}
            for title, hours in (
                ("RSSI · 24 小时", 24),
                ("RSSI · 7 天", 168),
                ("RSSI · 30 天", 720),
            )
        ]
        views.append({"title": name, "path": path, "subview": True,
                      "back_path": f"/{PATH}/overview", "cards": [detail, *graphs]})
    return {"title": TITLE, "views": views}
