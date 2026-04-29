from app.wiser import (
    build_deep_dive,
    boost_room_payload,
    hot_water_override_payload,
    normalize_snapshot,
    set_room_target_payload,
)


def sample_domain():
    return {
        "System": {
            "BrandName": "Drayton",
            "SystemMode": "Heat",
            "UnixTime": 1_710_000_000,
            "EcoModeEnabled": True,
            "ComfortModeEnabled": False,
            "UserOverridesActive": True,
            "CloudConnectionStatus": "Connected",
            "OpenThermConnectionStatus": "Connected",
        },
        "Device": [
            {
                "id": 1,
                "ProductType": "Controller",
                "ModelIdentifier": "HubR",
                "ActiveFirmwareVersion": "1.2.3",
            },
            {
                "id": 2,
                "ProductType": "RoomStat",
                "ProductModel": "Room thermostat",
                "BatteryLevel": "Normal",
                "BatteryVoltage": 26,
                "ReceptionOfDevice": {"Rssi": -62},
            },
            {
                "id": 3,
                "ProductType": "iTRV",
                "ProductModel": "Radiator thermostat",
                "BatteryLevel": "Low",
                "BatteryVoltage": 25,
                "ReceptionOfDevice": {"Rssi": -91},
            },
        ],
        "RoomStat": [
            {"id": 2, "MeasuredTemperature": 202, "MeasuredHumidity": 55, "SetPoint": 210}
        ],
        "SmartValve": [
            {"id": 3, "MeasuredTemperature": 201, "SetPoint": 215, "PercentageDemand": 40}
        ],
        "Room": [
            {
                "id": 10,
                "Name": "Kitchen",
                "Mode": "Auto",
                "CalculatedTemperature": 204,
                "CurrentSetPoint": 210,
                "ScheduledSetPoint": 200,
                "ManualSetPoint": 190,
                "PercentageDemand": 55,
                "ControlOutputState": "On",
                "SetpointOrigin": "FromSchedule",
                "OverrideType": "None",
                "SmartValveIds": [3],
                "RoomStatId": 2,
                "HeatingActuatorIds": [],
                "WindowDetectionActive": True,
                "WindowState": "Closed",
            }
        ],
        "HeatingChannel": [
            {
                "id": 1,
                "Name": "Heating",
                "PercentageDemand": 55,
                "HeatingRelayState": "On",
                "DemandOnOffOutput": "On",
                "RoomIds": [10],
            }
        ],
        "HotWater": [
            {
                "id": 1,
                "Mode": "Auto",
                "WaterHeatingState": "Off",
                "HotWaterRelayState": "Off",
                "HotWaterDescription": "FromSchedule",
                "OverrideType": "None",
            }
        ],
    }


def test_normalize_snapshot_maps_rooms_system_and_devices():
    snapshot = normalize_snapshot(sample_domain(), {"Station": {"Hostname": "WiserHeat123"}})

    assert snapshot["system"]["name"] == "WiserHeat123"
    assert snapshot["system"]["heating_demand"] == 55
    assert snapshot["system"]["heating_on"] is True
    assert snapshot["system"]["rooms_calling_for_heat"] == 1
    assert snapshot["system"]["average_room_temperature"] == 20.4

    room = snapshot["rooms"][0]
    assert room["name"] == "Kitchen"
    assert room["current_temperature"] == 20.4
    assert room["target_temperature"] == 21.0
    assert room["humidity"] == 55
    assert room["device_ids"] == [2, 3]

    trv = next(device for device in snapshot["devices"] if device["product_type"] == "iTRV")
    assert trv["room_name"] == "Kitchen"
    assert trv["battery_percent"] == 20
    assert trv["device_signal_percent"] == 18
    assert snapshot["alerts"]


def test_control_payloads_match_wiser_v2_shapes():
    assert set_room_target_payload(20.5, 60) == {
        "RequestOverride": {"Type": "Manual", "SetPoint": 205, "DurationMinutes": 60}
    }
    assert boost_room_payload(1.5, 30) == {
        "RequestOverride": {"Type": "Boost", "DurationMinutes": 30, "IncreaseSetPointBy": 15}
    }
    assert hot_water_override_payload("on", 30) == {
        "RequestOverride": {"Type": "Manual", "SetPoint": 1100, "DurationMinutes": 30}
    }


def test_build_deep_dive_includes_raw_device_relationships():
    schedules = {
        "Heating": [{"id": 7, "Name": "Kitchen schedule", "Monday": {"Time": [360], "SetPoint": [210]}}],
        "OnOff": [{"id": 8, "Name": "Water schedule"}],
    }
    domain = sample_domain()
    domain["Room"][0]["ScheduleId"] = 7
    domain["HotWater"][0]["ScheduleId"] = 8

    deep_dive = build_deep_dive(domain, {"Station": {"Hostname": "WiserHeat123"}}, schedules)

    assert deep_dive["entity_counts"]["Device"] == 3
    room_stat = next(device for device in deep_dive["devices"] if device["product_type"] == "RoomStat")
    assert room_stat["room"]["name"] == "Kitchen"
    assert room_stat["heating_channel"]["name"] == "Heating"
    assert room_stat["schedule"]["raw"]["Name"] == "Kitchen schedule"
    assert room_stat["raw"]["Device"]["id"] == 2
    assert room_stat["raw"]["RoomStat"]["MeasuredHumidity"] == 55
    assert deep_dive["raw"]["schedules"] == schedules
