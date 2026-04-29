from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

import httpx


TEMP_ERROR = 2000
TEMP_MINIMUM = 5.0
TEMP_MAXIMUM = 30.0
TEMP_OFF = -20.0
TEMP_HW_ON = 110.0
TEMP_HW_OFF = -20.0
MAX_BOOST_INCREASE = 5.0


class WiserHubError(RuntimeError):
    """Base error raised when the Heat Hub cannot be queried or controlled."""


class WiserHubAuthenticationError(WiserHubError):
    """Raised when the Heat Hub rejects the configured secret."""


class WiserHubConnectionError(WiserHubError):
    """Raised when the Heat Hub cannot be reached."""


class WiserHubResponseError(WiserHubError):
    """Raised when the Heat Hub returns an unexpected response."""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def unix_to_iso(value: int | float | None) -> str | None:
    if not value:
        return None
    try:
        return datetime.fromtimestamp(float(value), timezone.utc).replace(microsecond=0).isoformat()
    except (OverflowError, OSError, ValueError):
        return None


def from_wiser_temp(value: int | float | None, kind: str = "set") -> float | None:
    if value is None:
        return None
    try:
        temp = float(value)
    except (TypeError, ValueError):
        return None
    if temp >= TEMP_ERROR:
        return TEMP_MINIMUM
    temp = round(temp / 10, 1)
    if kind == "current" and temp < TEMP_OFF:
        return TEMP_MINIMUM
    if kind == "set" and temp < TEMP_MINIMUM and temp != TEMP_OFF:
        return TEMP_MINIMUM
    return temp


def to_wiser_temp(value: float, kind: str = "set") -> int:
    temp = float(value)
    if kind == "delta":
        temp = max(0.0, min(MAX_BOOST_INCREASE, temp))
    elif kind == "hotwater" and temp in {TEMP_HW_ON, TEMP_HW_OFF}:
        pass
    else:
        temp = max(TEMP_MINIMUM, min(TEMP_MAXIMUM, temp))
    return int(round(temp * 10))


def effective_room_mode(mode: str | None, current_setpoint: float | None) -> str:
    if (mode or "").casefold() == "manual" and current_setpoint == TEMP_OFF:
        return "Off"
    if (mode or "").casefold() == "manual":
        return "Manual"
    if (mode or "").casefold() == "auto":
        return "Auto"
    return mode or "Unknown"


def battery_percent(product_type: str | None, voltage_tenths: int | float | None, level: str | None) -> int | None:
    if not level or level == "No Battery" or voltage_tenths is None:
        return None
    voltage = float(voltage_tenths) / 10
    if product_type == "RoomStat":
        percent = round(((voltage - 1.7) / (2.7 - 1.7)) * 100)
        return max(0, min(100, percent))
    if product_type == "iTRV":
        if voltage >= 3.0:
            return 100
        mapping = {3.0: 100, 2.9: 80, 2.8: 60, 2.7: 40, 2.6: 30, 2.5: 20, 2.4: 10, 2.3: 0}
        return mapping.get(round(voltage, 1), 0)
    return None


def signal_percent(reception: dict[str, Any] | None) -> int | None:
    if not reception:
        return None
    rssi = reception.get("Rssi")
    if rssi in (None, 0):
        return None
    try:
        return max(0, min(100, int(2 * (float(rssi) + 100))))
    except (TypeError, ValueError):
        return None


def room_device_ids(room: dict[str, Any]) -> list[int]:
    ids: list[int] = []
    ids.extend(room.get("SmartValveIds") or [])
    ids.extend(room.get("HeatingActuatorIds") or [])
    room_stat_id = room.get("RoomStatId")
    if room_stat_id:
        ids.append(room_stat_id)
    underfloor_id = room.get("UnderFloorHeatingId")
    if underfloor_id:
        ids.append(underfloor_id)
    return sorted({int(device_id) for device_id in ids if device_id is not None})


def set_room_target_payload(temperature: float, duration_minutes: int | None = None) -> dict[str, Any]:
    override: dict[str, Any] = {
        "Type": "Manual",
        "SetPoint": to_wiser_temp(temperature),
    }
    if duration_minutes is not None:
        override["DurationMinutes"] = int(duration_minutes)
    return {"RequestOverride": override}


def boost_room_payload(increase_c: float, duration_minutes: int) -> dict[str, Any]:
    return {
        "RequestOverride": {
            "Type": "Boost",
            "DurationMinutes": int(duration_minutes),
            "IncreaseSetPointBy": to_wiser_temp(increase_c, "delta"),
        }
    }


def cancel_override_payload() -> dict[str, Any]:
    return {"RequestOverride": {"Type": "None"}}


def hot_water_override_payload(state: str, duration_minutes: int | None = None) -> dict[str, Any]:
    normalised_state = state.strip().lower()
    if normalised_state not in {"on", "off"}:
        raise ValueError("Hot water state must be on or off")
    setpoint = TEMP_HW_ON if normalised_state == "on" else TEMP_HW_OFF
    override: dict[str, Any] = {
        "Type": "Manual",
        "SetPoint": to_wiser_temp(setpoint, "hotwater"),
    }
    if duration_minutes is not None:
        override["DurationMinutes"] = int(duration_minutes)
    return {"RequestOverride": override}


class WiserHubClient:
    def __init__(self, host: str, secret: str, timeout_seconds: float = 8.0) -> None:
        self.host = host
        self.secret = secret
        self.timeout_seconds = timeout_seconds
        self.base_url = f"http://{host}/data/v2"

    async def get_snapshot(self) -> dict[str, Any]:
        domain = await self._request("GET", "domain/")
        network = await self._request("GET", "network/")
        opentherm = await self._request("GET", "opentherm/", allow_404=True)
        return normalize_snapshot(domain, network, opentherm)

    async def get_deep_dive(self) -> dict[str, Any]:
        domain = await self._request("GET", "domain/")
        network = await self._request("GET", "network/")
        schedules = await self._request("GET", "schedules/")
        opentherm = await self._request("GET", "opentherm/", allow_404=True)
        return build_deep_dive(domain, network, schedules, opentherm)

    async def set_room_target(
        self, room_id: int, temperature: float, duration_minutes: int | None = None
    ) -> None:
        await self._request(
            "PATCH",
            f"domain/Room/{room_id}",
            json_body=set_room_target_payload(temperature, duration_minutes),
        )

    async def boost_room(self, room_id: int, increase_c: float, duration_minutes: int) -> None:
        await self._request(
            "PATCH",
            f"domain/Room/{room_id}",
            json_body=boost_room_payload(increase_c, duration_minutes),
        )

    async def cancel_room_override(self, room_id: int) -> None:
        await self._request(
            "PATCH",
            f"domain/Room/{room_id}",
            json_body=cancel_override_payload(),
        )

    async def cancel_all_overrides(self) -> None:
        await self._request(
            "PATCH",
            "domain/System",
            json_body={"RequestOverride": {"Type": "CancelUserOverrides"}},
        )

    async def set_hot_water(self, hot_water_id: int, state: str, duration_minutes: int | None = None) -> None:
        await self._request(
            "PATCH",
            f"domain/HotWater/{hot_water_id}",
            json_body=hot_water_override_payload(state, duration_minutes),
        )

    async def cancel_hot_water_override(self, hot_water_id: int) -> None:
        await self._request(
            "PATCH",
            f"domain/HotWater/{hot_water_id}",
            json_body=cancel_override_payload(),
        )

    async def _request(
        self,
        method: str,
        path: str,
        json_body: dict[str, Any] | None = None,
        allow_404: bool = False,
    ) -> dict[str, Any]:
        clean_path = path.strip("/")
        url = f"{self.base_url}/{clean_path}"
        if path.endswith("/"):
            url += "/"
        headers = {
            "SECRET": self.secret,
            "Content-Type": "application/json",
            "Connection": "close",
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds, headers=headers) as client:
                response = await client.request(method, url, json=json_body)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout, httpx.NetworkError) as exc:
            raise WiserHubConnectionError(f"Cannot reach Wiser Heat Hub at {self.host}") from exc

        if response.status_code == 401:
            raise WiserHubAuthenticationError("Wiser Heat Hub rejected the configured secret")
        if response.status_code == 404 and allow_404:
            return {}
        if response.status_code == 404:
            raise WiserHubResponseError(f"Wiser endpoint not found: {path}")
        if response.status_code >= 400:
            raise WiserHubResponseError(
                f"Wiser Heat Hub returned HTTP {response.status_code} for {method} {path}"
            )

        if method.upper() == "GET" and response.content:
            return _decode_json(response.content)
        return {}


def _decode_json(content: bytes) -> dict[str, Any]:
    try:
        decoded = json.loads(content)
    except json.JSONDecodeError:
        cleaned = re.sub(rb"[^\x09\x0A\x0D\x20-\x7E]+", b"", content)
        decoded = json.loads(cleaned.decode("utf-8", errors="ignore"))
    if not isinstance(decoded, dict):
        raise WiserHubResponseError("Wiser Heat Hub returned JSON that was not an object")
    return decoded


def normalize_snapshot(
    domain: dict[str, Any], network: dict[str, Any] | None = None, opentherm: dict[str, Any] | None = None
) -> dict[str, Any]:
    network = network or {}
    opentherm = opentherm or {}
    rooms = _normalize_rooms(domain)
    devices = _normalize_devices(domain, rooms)
    heating_channels = _normalize_heating_channels(domain)
    hot_water = _normalize_hot_water(domain)
    system = _normalize_system(domain, network, opentherm, rooms, heating_channels, hot_water)

    return {
        "captured_at": utc_now_iso(),
        "system": system,
        "rooms": rooms,
        "heating_channels": heating_channels,
        "hot_water": hot_water,
        "devices": devices,
        "alerts": _build_alerts(rooms, devices, system),
    }


def build_deep_dive(
    domain: dict[str, Any],
    network: dict[str, Any] | None = None,
    schedules: dict[str, Any] | None = None,
    opentherm: dict[str, Any] | None = None,
) -> dict[str, Any]:
    network = network or {}
    schedules = schedules or {}
    opentherm = opentherm or {}
    snapshot = normalize_snapshot(domain, network, opentherm)
    rooms_by_id = {room["id"]: room for room in snapshot["rooms"]}
    channels_by_room_id = {
        room_id: channel
        for channel in snapshot["heating_channels"]
        for room_id in (channel.get("room_ids") or [])
    }
    schedules_by_id = _index_schedules(schedules)

    devices = [
        _build_device_deep_record(device, domain, snapshot, rooms_by_id, channels_by_room_id, schedules_by_id)
        for device in domain.get("Device", [])
    ]

    return {
        "captured_at": snapshot["captured_at"],
        "entity_counts": _entity_counts(domain, network, schedules, opentherm),
        "snapshot": snapshot,
        "devices": sorted(
            devices,
            key=lambda item: (
                str((item.get("room") or {}).get("name") or ""),
                str(item.get("product_type") or ""),
                item.get("id") or 0,
            ),
        ),
        "rooms": [_build_room_deep_record(room, domain, channels_by_room_id, schedules_by_id) for room in snapshot["rooms"]],
        "system": {
            "normalized": snapshot["system"],
            "raw": {
                "System": domain.get("System", {}),
                "Network": network,
                "OpenTherm": opentherm,
                "Cloud": domain.get("Cloud", {}),
                "Zigbee": domain.get("Zigbee", {}),
                "UpgradeInfo": domain.get("UpgradeInfo", {}),
                "DeviceCapabilityMatrix": domain.get("DeviceCapabilityMatrix", {}),
            },
        },
        "hot_water": _build_hot_water_deep_record(snapshot.get("hot_water"), domain, schedules_by_id),
        "raw": {
            "domain": domain,
            "network": network,
            "schedules": schedules,
            "opentherm": opentherm,
        },
    }


def _build_device_deep_record(
    device: dict[str, Any],
    domain: dict[str, Any],
    snapshot: dict[str, Any],
    rooms_by_id: dict[int, dict[str, Any]],
    channels_by_room_id: dict[int, dict[str, Any]],
    schedules_by_id: dict[int, dict[str, Any]],
) -> dict[str, Any]:
    device_id = device.get("id")
    product_type = device.get("ProductType", "Unknown")
    detail_collection, detail = _device_detail(product_type, device_id, domain)
    normalized = next((item for item in snapshot["devices"] if item.get("id") == device_id), {})
    room = rooms_by_id.get(normalized.get("room_id"))
    channel = channels_by_room_id.get(room["id"]) if room else None
    schedule_id = detail.get("ScheduleId") or (room or {}).get("schedule_id")
    schedule = schedules_by_id.get(schedule_id) if schedule_id is not None else None

    return {
        "id": device_id,
        "name": normalized.get("name") or f"{product_type}-{device_id}",
        "product_type": product_type,
        "detail_collection": detail_collection,
        "field_count": len(device) + len(detail),
        "normalized": normalized,
        "room": room,
        "heating_channel": channel,
        "schedule": schedule,
        "raw": {
            "Device": device,
            detail_collection: detail,
        },
    }


def _build_room_deep_record(
    room: dict[str, Any],
    domain: dict[str, Any],
    channels_by_room_id: dict[int, dict[str, Any]],
    schedules_by_id: dict[int, dict[str, Any]],
) -> dict[str, Any]:
    raw_room = next((item for item in domain.get("Room", []) if item.get("id") == room.get("id")), {})
    device_ids = set(room.get("device_ids", []))
    raw_devices = [device for device in domain.get("Device", []) if device.get("id") in device_ids]
    schedule = schedules_by_id.get(room.get("schedule_id"))
    return {
        "id": room.get("id"),
        "name": room.get("name"),
        "normalized": room,
        "heating_channel": channels_by_room_id.get(room.get("id")),
        "schedule": schedule,
        "raw": {
            "Room": raw_room,
            "Device": raw_devices,
        },
    }


def _build_hot_water_deep_record(
    hot_water: dict[str, Any] | None,
    domain: dict[str, Any],
    schedules_by_id: dict[int, dict[str, Any]],
) -> dict[str, Any] | None:
    if not hot_water:
        return None
    raw_hot_water = next((item for item in domain.get("HotWater", []) if item.get("id") == hot_water.get("id")), {})
    return {
        "id": hot_water.get("id"),
        "name": hot_water.get("name"),
        "normalized": hot_water,
        "schedule": schedules_by_id.get(hot_water.get("schedule_id")),
        "raw": {
            "HotWater": raw_hot_water,
        },
    }


def _device_detail(
    product_type: str | None, device_id: int | None, domain: dict[str, Any]
) -> tuple[str, dict[str, Any]]:
    product_map = {
        "iTRV": ("SmartValve", "id"),
        "RoomStat": ("RoomStat", "id"),
        "SmartPlug": ("SmartPlug", "id"),
        "HeatingActuator": ("HeatingActuator", "id"),
        "UnderFloorHeating": ("UnderFloorHeating", "id"),
        "Controller": ("System", None),
        "Shutter": ("Shutter", "DeviceId"),
        "OnOffLight": ("Light", "DeviceId"),
        "DimmableLight": ("Light", "DeviceId"),
    }
    collection, id_field = product_map.get(product_type or "", (product_type or "Detail", "id"))
    if collection == "System":
        return collection, domain.get("System", {})
    values = domain.get(collection, [])
    if isinstance(values, list):
        return collection, next((item for item in values if item.get(id_field or "id") == device_id), {})
    return collection, values if isinstance(values, dict) else {}


def _index_schedules(schedules: dict[str, Any]) -> dict[int, dict[str, Any]]:
    indexed: dict[int, dict[str, Any]] = {}
    for collection_name, values in schedules.items():
        if not isinstance(values, list):
            continue
        for value in values:
            if not isinstance(value, dict) or value.get("id") is None:
                continue
            indexed[value["id"]] = {
                "type": collection_name,
                "raw": value,
            }
    return indexed


def _entity_counts(
    domain: dict[str, Any],
    network: dict[str, Any],
    schedules: dict[str, Any],
    opentherm: dict[str, Any],
) -> dict[str, int]:
    counts: dict[str, int] = {}
    for source in (domain, network, schedules, opentherm):
        for key, value in source.items():
            if isinstance(value, list):
                counts[key] = len(value)
            elif isinstance(value, dict):
                counts[key] = len(value)
            else:
                counts[key] = 1
    return dict(sorted(counts.items()))


def _normalize_rooms(domain: dict[str, Any]) -> list[dict[str, Any]]:
    room_stats = {item.get("id"): item for item in domain.get("RoomStat", [])}
    normalised = []
    for room in domain.get("Room", []):
        current_setpoint = from_wiser_temp(room.get("CurrentSetPoint"))
        room_stat = room_stats.get(room.get("RoomStatId"))
        humidity = room_stat.get("MeasuredHumidity") if room_stat else None
        device_ids = room_device_ids(room)
        normalised.append(
            {
                "id": room.get("id"),
                "name": room.get("Name", f"Room {room.get('id')}"),
                "mode": effective_room_mode(room.get("Mode"), current_setpoint),
                "raw_mode": room.get("Mode", "Unknown"),
                "current_temperature": from_wiser_temp(room.get("CalculatedTemperature"), "current"),
                "target_temperature": current_setpoint,
                "displayed_setpoint": from_wiser_temp(room.get("DisplayedSetPoint"), "current"),
                "scheduled_temperature": from_wiser_temp(room.get("ScheduledSetPoint")),
                "manual_temperature": from_wiser_temp(room.get("ManualSetPoint")),
                "humidity": humidity,
                "percentage_demand": room.get("PercentageDemand", 0),
                "is_heating": room.get("ControlOutputState") == "On",
                "control_output_state": room.get("ControlOutputState", "Unknown"),
                "setpoint_origin": room.get("SetpointOrigin", room.get("SetPointOrigin", "Unknown")),
                "override_type": room.get("OverrideType", "None"),
                "boost_ends_at": unix_to_iso(room.get("OverrideTimeoutUnixTime")),
                "window_state": room.get("WindowState", "Unknown"),
                "window_detection_active": room.get("WindowDetectionActive"),
                "heating_rate": room.get("HeatingRate", "Unknown"),
                "heating_type": room.get("HeatingType", "Unknown"),
                "demand_type": room.get("DemandType", "Unknown"),
                "device_ids": device_ids,
                "smart_valve_ids": sorted(room.get("SmartValveIds") or []),
                "heating_actuator_ids": sorted(room.get("HeatingActuatorIds") or []),
                "room_stat_id": room.get("RoomStatId"),
                "schedule_id": room.get("ScheduleId"),
            }
        )
    return sorted(normalised, key=lambda item: (str(item["name"]).lower(), item["id"] or 0))


def _normalize_devices(domain: dict[str, Any], rooms: list[dict[str, Any]]) -> list[dict[str, Any]]:
    room_lookup: dict[int, dict[str, Any]] = {}
    for room in rooms:
        for device_id in room["device_ids"]:
            room_lookup[device_id] = {"id": room["id"], "name": room["name"]}

    by_type = {
        "iTRV": {item.get("id"): item for item in domain.get("SmartValve", [])},
        "RoomStat": {item.get("id"): item for item in domain.get("RoomStat", [])},
        "HeatingActuator": {item.get("id"): item for item in domain.get("HeatingActuator", [])},
        "UnderFloorHeating": {item.get("id"): item for item in domain.get("UnderFloorHeating", [])},
    }

    devices = []
    for device in domain.get("Device", []):
        product_type = device.get("ProductType", "Unknown")
        detail = by_type.get(product_type, {}).get(device.get("id"), {})
        room = room_lookup.get(device.get("id"), {})
        battery_voltage = device.get("BatteryVoltage")
        controller_signal = signal_percent(device.get("ReceptionOfController"))
        device_signal = signal_percent(device.get("ReceptionOfDevice"))
        devices.append(
            {
                "id": device.get("id"),
                "name": f"{product_type}-{device.get('id')}",
                "product_type": product_type,
                "product_model": device.get("ProductModel", "Unknown"),
                "model": device.get("ModelIdentifier", "Unknown"),
                "serial_number": device.get("SerialNumber", "Unknown"),
                "firmware_version": device.get("ActiveFirmwareVersion", "Unknown"),
                "room_id": room.get("id"),
                "room_name": room.get("name"),
                "battery_level": device.get("BatteryLevel", "No Battery"),
                "battery_voltage": round(float(battery_voltage) / 10, 1) if battery_voltage is not None else None,
                "battery_percent": battery_percent(product_type, battery_voltage, device.get("BatteryLevel")),
                "displayed_signal_strength": device.get("DisplayedSignalStrength", "Unknown"),
                "controller_signal_percent": controller_signal,
                "device_signal_percent": device_signal,
                "current_temperature": from_wiser_temp(detail.get("MeasuredTemperature"), "current"),
                "target_temperature": from_wiser_temp(detail.get("SetPoint")),
                "percentage_demand": detail.get("PercentageDemand"),
                "node_id": device.get("NodeId"),
                "parent_node_id": device.get("ParentNodeId"),
            }
        )
    return sorted(devices, key=lambda item: (str(item["room_name"] or ""), str(item["product_type"]), item["id"] or 0))


def _normalize_heating_channels(domain: dict[str, Any]) -> list[dict[str, Any]]:
    channels = []
    for channel in domain.get("HeatingChannel", []):
        channels.append(
            {
                "id": channel.get("id"),
                "name": channel.get("Name", f"Channel {channel.get('id')}"),
                "percentage_demand": channel.get("PercentageDemand", 0),
                "heating_relay_state": channel.get("HeatingRelayState", "Unknown"),
                "demand_on_off_output": channel.get("DemandOnOffOutput", "Unknown"),
                "room_ids": channel.get("RoomIds", []),
                "is_smart_valve_preventing_demand": channel.get("IsSmartValvePreventingDemand", False),
            }
        )
    return channels


def _normalize_hot_water(domain: dict[str, Any]) -> dict[str, Any] | None:
    hot_water_items = domain.get("HotWater") or []
    if not hot_water_items:
        return None
    hot_water = hot_water_items[0]
    return {
        "id": hot_water.get("id"),
        "name": "Hot Water",
        "mode": hot_water.get("Mode", "Unknown"),
        "current_state": hot_water.get("HotWaterRelayState", "Unknown"),
        "water_heating_state": hot_water.get("WaterHeatingState", "Unknown"),
        "is_heating": hot_water.get("WaterHeatingState") == "On",
        "control_source": hot_water.get("HotWaterDescription", "Unknown"),
        "override_type": hot_water.get("OverrideType", "None"),
        "boost_ends_at": unix_to_iso(hot_water.get("OverrideTimeoutUnixTime")),
        "schedule_id": hot_water.get("ScheduleId"),
    }


def _normalize_system(
    domain: dict[str, Any],
    network: dict[str, Any],
    opentherm: dict[str, Any],
    rooms: list[dict[str, Any]],
    heating_channels: list[dict[str, Any]],
    hot_water: dict[str, Any] | None,
) -> dict[str, Any]:
    system = domain.get("System", {})
    controller = next(
        (device for device in domain.get("Device", []) if device.get("ProductType") == "Controller"),
        {},
    )
    station = network.get("Station", {})
    heat_demand = max([channel["percentage_demand"] or 0 for channel in heating_channels] or [0])
    rooms_calling = sum(1 for room in rooms if room["is_heating"] or (room["percentage_demand"] or 0) > 0)
    room_temps = [room["current_temperature"] for room in rooms if room["current_temperature"] is not None]
    avg_temp = round(sum(room_temps) / len(room_temps), 1) if room_temps else None
    return {
        "name": station.get("Hostname") or controller.get("ModelIdentifier") or "Wiser Heat Hub",
        "brand_name": system.get("BrandName", "Wiser"),
        "model": controller.get("ModelIdentifier", "Unknown"),
        "firmware_version": controller.get("ActiveFirmwareVersion", "Unknown"),
        "active_system_version": system.get("ActiveSystemVersion", "Unknown"),
        "hardware_generation": system.get("HardwareGeneration"),
        "system_mode": system.get("SystemMode", "Unknown"),
        "hub_time": unix_to_iso(system.get("UnixTime")),
        "cloud_connection_status": system.get("CloudConnectionStatus", "Unknown"),
        "pairing_status": system.get("PairingStatus", "Unknown"),
        "eco_mode_enabled": system.get("EcoModeEnabled"),
        "comfort_mode_enabled": system.get("ComfortModeEnabled"),
        "away_mode_enabled": system.get("OverrideType") == "Away",
        "user_overrides_active": system.get("UserOverridesActive", False),
        "heating_button_override_state": system.get("HeatingButtonOverrideState", "Unknown"),
        "hot_water_button_override_state": system.get("HotWaterButtonOverrideState", "Unknown"),
        "heating_demand": heat_demand,
        "heating_on": any(
            channel["heating_relay_state"] == "On" or channel["demand_on_off_output"] == "On"
            for channel in heating_channels
        ),
        "rooms_calling_for_heat": rooms_calling,
        "average_room_temperature": avg_temp,
        "room_count": len(rooms),
        "hot_water_on": bool(hot_water and hot_water["is_heating"]),
        "network": {
            "hostname": station.get("Hostname"),
            "ip_address": station.get("IPAddress"),
            "ssid": station.get("SSID"),
            "mac_address": station.get("MACAddress"),
        },
        "opentherm_connection_status": (
            system.get("OpenThermConnectionStatus")
            or opentherm.get("ConnectionStatus")
            or opentherm.get("connection_status")
            or "Unknown"
        ),
    }


def _build_alerts(
    rooms: list[dict[str, Any]], devices: list[dict[str, Any]], system: dict[str, Any]
) -> list[dict[str, str]]:
    alerts: list[dict[str, str]] = []
    for room in rooms:
        if room.get("window_detection_active") and room.get("window_state") == "Open":
            alerts.append({"level": "warning", "message": f"{room['name']} window is detected open"})
    for device in devices:
        battery = device.get("battery_percent")
        if battery is not None and battery <= 20:
            alerts.append({"level": "warning", "message": f"{device['name']} battery is low ({battery}%)"})
        signal = device.get("device_signal_percent") or device.get("controller_signal_percent")
        if signal is not None and signal <= 20:
            alerts.append({"level": "warning", "message": f"{device['name']} signal is weak ({signal}%)"})
    if system.get("cloud_connection_status") not in {None, "Connected", "Unknown"}:
        alerts.append(
            {
                "level": "info",
                "message": f"Cloud connection is {system['cloud_connection_status']}; local monitoring can still work",
            }
        )
    return alerts
