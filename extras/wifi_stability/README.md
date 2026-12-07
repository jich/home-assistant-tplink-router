# Wi-Fi Stability Monitor

This optional Home Assistant integration uses client trackers from TP-Link Router. It creates one RSSI sensor per wireless MAC address plus sensors for link status, observed AP changes, and the 24-hour RSSI range. The overview shows the number of online clients per AP. Each client has its own 24-hour, 7-day and 30-day signal graphs.

## Install

1. Enable client tracking in TP-Link Router. Confirm the wireless trackers report a numeric negative `signal` in dBm. AP and band come from `ap_name` and `band`.
2. Copy the `custom_components/wifi_stability` directory from this folder into your Home Assistant configuration directory's `custom_components` directory. In a Container installation, keep that directory on the persistent `/config` mount.
3. Merge the following into `configuration.yaml`. Add the entries to any existing `sensor` list and `lovelace.dashboards` mapping.

   ```yaml
   sensor:
     - platform: wifi_stability

   lovelace:
     dashboards:
       wifi-stability:
         mode: yaml
         title: Wi-Fi Stability Monitor
         icon: mdi:wifi
         show_in_sidebar: true
         filename: wifi_stability_dashboard.yaml
   ```

4. Check the Home Assistant configuration and restart. The integration generates `wifi_stability_dashboard.yaml` and updates it when devices are discovered. Open **Wi-Fi Stability Monitor** in the sidebar.

Keep the RSSI sensors included in Recorder. The 7- and 30-day graphs use hourly statistics for readings older than the detailed history retention period. Statistics start after installation. Roaming counts reflect AP changes observed in consecutive online tracker updates.

## TL-R470GP-AC V7.0

On firmware that reports RSSI and band inside `rf_entry`, [the library patch](tplinkrouterc6u-rf-entry.patch) copies those fields into the wireless client record when the corresponding top-level values are absent. AP names still come from the router's existing client data. The monitor was deployed with the patched `tplinkrouterc6u` 5.44.0 on Home Assistant 2026.11.1.

Apply the patch at the root of the matching `tplinkrouterc6u` source tree before building a wheel. For Home Assistant Container, keep the wheel on the persistent configuration volume and reference it using a `file:///config/…` requirement for `tplink_router`. Keep the wheel version aligned with the integration's library requirement when upgrading.
