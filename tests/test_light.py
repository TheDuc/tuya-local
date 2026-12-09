"""Tests for the light entity."""

import base64
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.components.light import ColorMode
from pytest_homeassistant.common import MockConfigEntry

from custom_components.tuya_local.const import (
    CONF_DEVICE_ID,
    CONF_PROTOCOL_VERSION,
    CONF_TYPE,
    DOMAIN,
)
from custom_components.tuya_local.helpers.device_config import (
    TuyaEntityConfig,
    get_config,
)
from custom_components.tuya_local.light import (
    LSCRGBCCTLight,
    TuyaLocalLight,
    _light_for_config,
    async_setup_entry,
)


@pytest.mark.asyncio
async def test_init_entry(hass):
    """Test the initialisation."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_TYPE: "goldair_gpph_heater",
            CONF_DEVICE_ID: "dummy",
            CONF_PROTOCOL_VERSION: "auto",
        },
    )
    # although async, the async_add_entities function passed to
    # async_setup_entry is called truly asynchronously. If we use
    # AsyncMock, it expects us to await the result.
    m_add_entities = Mock()
    m_device = AsyncMock()

    hass.data[DOMAIN] = {}
    hass.data[DOMAIN]["dummy"] = {}
    hass.data[DOMAIN]["dummy"]["device"] = m_device

    await async_setup_entry(hass, entry, m_add_entities)
    assert type(hass.data[DOMAIN]["dummy"]["light_display"]) is TuyaLocalLight
    m_add_entities.assert_called_once()


@pytest.mark.asyncio
async def test_init_entry_fails_if_device_has_no_light(hass):
    """Test initialisation when device has no matching entity"""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_TYPE: "smartplugv1",
            CONF_DEVICE_ID: "dummy",
            CONF_PROTOCOL_VERSION: "auto",
        },
    )
    # although async, the async_add_entities function passed to
    # async_setup_entry is called truly asynchronously. If we use
    # AsyncMock, it expects us to await the result.
    m_add_entities = Mock()
    m_device = AsyncMock()

    hass.data[DOMAIN] = {}
    hass.data[DOMAIN]["dummy"] = {}
    hass.data[DOMAIN]["dummy"]["device"] = m_device
    try:
        await async_setup_entry(hass, entry, m_add_entities)
        assert False
    except ValueError:
        pass
    m_add_entities.assert_not_called()


@pytest.mark.asyncio
async def test_init_entry_fails_if_config_is_missing(hass):
    """Test initialisation when device has no matching entity"""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_TYPE: "non_existing",
            CONF_DEVICE_ID: "dummy",
            CONF_PROTOCOL_VERSION: "auto",
        },
    )
    # although async, the async_add_entities function passed to
    # async_setup_entry is called truly asynchronously. If we use
    # AsyncMock, it expects us to await the result.
    m_add_entities = Mock()
    m_device = AsyncMock()

    hass.data[DOMAIN] = {}
    hass.data[DOMAIN]["dummy"] = {}
    hass.data[DOMAIN]["dummy"]["device"] = m_device
    try:
        await async_setup_entry(hass, entry, m_add_entities)
        assert False
    except ValueError:
        pass
    m_add_entities.assert_not_called()


@pytest.mark.asyncio
async def test_async_turn_on_with_white_param():
    """Test using WHITE param for async_turn_on."""
    mock_device = AsyncMock()
    mock_device.get_property = Mock()
    dps = {"1": True, "2": "colour", "3": 1000, "4": "ABCDEFFF"}
    mock_device.get_property.side_effect = lambda arg: dps[arg]
    mock_config = Mock()
    config = TuyaEntityConfig(
        mock_config,
        {
            "entity": "light",
            "dps": [
                {
                    "id": "1",
                    "name": "switch",
                    "type": "boolean",
                },
                {
                    "id": "2",
                    "name": "color_mode",
                    "type": "string",
                    "mapping": [
                        {
                            "dps_val": "white",
                            "value": "white",
                        },
                        {
                            "dps_val": "colour",
                            "value": "hs",
                        },
                    ],
                },
                {
                    "id": "3",
                    "name": "brightness",
                    "type": "integer",
                    "range": {
                        "min": 10,
                        "max": 1000,
                    },
                },
                {
                    "id": "4",
                    "name": "hs",
                    "type": "hex",
                },
            ],
        },
    )
    light = TuyaLocalLight(mock_device, config)
    await light.async_turn_on(white=128)
    mock_device.async_set_properties.assert_called_once_with({"2": "white", "3": 506})


@pytest.mark.asyncio
async def test_async_turn_on_with_brightness_on_packed_dp():
    """Switch-on must merge cleanly when the dp is shared across sub-fields.

    On packed dps where switch / brightness / color all share the same dp id
    (e.g. dp 51 with different masks), the switch-on branch was previously
    skipped once the brightness branch had populated `settings[dp_id]`,
    leaving the bulb with brightness staged but not actually on.

    For masked switch dps, the merge is always safe — `get_values_to_set`
    with `pending_map=settings` ORs onto the existing pending value — so the
    final write contains the switch byte AND the brightness bytes.
    """
    mock_device = AsyncMock()
    mock_device.get_property = Mock()
    # Bulb currently off: switch byte (mask 0001) is 0, brightness is 0.
    dps = {"1": "000000000000"}
    mock_device.get_property.side_effect = lambda arg: dps[arg]
    mock_config = Mock()
    config = TuyaEntityConfig(
        mock_config,
        {
            "entity": "light",
            "dps": [
                {
                    "id": "1",
                    "name": "switch",
                    "type": "hex",
                    "mask": "000100000000",
                },
                {
                    "id": "1",
                    "name": "brightness",
                    "type": "hex",
                    "mask": "0000FFFF0000",
                    "range": {"min": 0, "max": 1000},
                },
            ],
        },
    )
    light = TuyaLocalLight(mock_device, config)
    await light.async_turn_on(brightness=255)
    mock_device.async_set_properties.assert_called_once()
    sent = mock_device.async_set_properties.call_args[0][0]
    sent_value = int(sent["1"], 16)
    # brightness bytes set
    assert sent_value & 0x0000FFFF0000 != 0
    # switch byte also set (this is the bug — was zero before the fix)
    assert sent_value & 0x000100000000 != 0


@pytest.mark.parametrize(
    ("brightness_range", "ha_value", "expected_dps", "path"),
    [
        # brightness_to_value() uses scale_to_ranged_value((1,255), target, bright).
        # For small DP ranges, low HA brightness maps below the configured minimum:
        #   (1, 6), 20   -> 20 * 6/255       = 0.470   -> below min 1
        #   (10, 15), 20 -> 20 * 6/255 + 9    = 9.470   -> below min 10
        #   (1, 6), 1    -> 1  * 6/255        = 0.024   -> below min 1 (HA minimum)
        # Each case is tested via both code paths: brightness and white.
        # 1-4. Original bug: low brightness maps below min
        ({"min": 1, "max": 6}, 1, 1, "brightness"),
        ({"min": 1, "max": 6}, 1, 1, "white"),
        ({"min": 1, "max": 6}, 20, 1, "brightness"),
        ({"min": 1, "max": 6}, 20, 1, "white"),
        # 5-6 Theoretical case for a light that uses 0 as a non-off brightness value.
        ({"min": 0, "max": 6}, 1, 0, "brightness"),
        ({"min": 0, "max": 6}, 1, 0, "white"),
        # 7-8. Generic min: not just tied to min=1
        ({"min": 10, "max": 15}, 20, 10, "brightness"),
        ({"min": 10, "max": 15}, 20, 10, "white"),
        # 9-10. Wide range snap: ensures bright=1 snaps to physical min, not proportional (3.92 -> 4)
        ({"min": 1, "max": 1000}, 1, 1, "brightness"),
        ({"min": 1, "max": 1000}, 1, 1, "white"),
        # 11-12. Wide offset range snap: proves snap uses actual DP min
        ({"min": 10, "max": 1000}, 1, 10, "brightness"),
        ({"min": 10, "max": 1000}, 1, 10, "white"),
        # 13-14. Normal mid-range value: proves we don't over-clamp
        ({"min": 1, "max": 6}, 128, 3, "brightness"),
        ({"min": 1, "max": 6}, 128, 3, "white"),
        # 15-16. Maximum value: proves upper bound is reachable
        ({"min": 1, "max": 6}, 255, 6, "brightness"),
        ({"min": 1, "max": 6}, 255, 6, "white"),
    ],
)
@pytest.mark.asyncio
async def test_async_turn_on_clamps_low_brightness_to_range_min(
    brightness_range, ha_value, expected_dps, path
):
    """Low non-zero HA brightness should clamp to the first DP range value.

    Tests both the regular brightness path (ATTR_BRIGHTNESS) and the white
    brightness path (ATTR_WHITE) in async_turn_on, ensuring brightness_to_value
    results below the DP minimum are clamped correctly.
    """
    mock_device = AsyncMock()
    mock_device.get_property = Mock()

    if path == "white":
        dps_config = [
            {"id": "1", "name": "switch", "type": "boolean"},
            {
                "id": "2",
                "name": "color_mode",
                "type": "string",
                "mapping": [
                    {"dps_val": "white", "value": "white"},
                    {"dps_val": "colour", "value": "hs"},
                ],
            },
            {
                "id": "3",
                "name": "brightness",
                "type": "integer",
                "range": brightness_range,
            },
        ]
        device_dps = {"1": True, "2": "white", "3": brightness_range["min"]}
        call_kwargs = {"white": ha_value}
        assert_dp = "3"
    else:
        dps_config = [
            {"id": "1", "name": "switch", "type": "boolean"},
            {
                "id": "2",
                "name": "brightness",
                "type": "integer",
                "range": brightness_range,
            },
        ]
        device_dps = {"1": True, "2": brightness_range["min"]}
        call_kwargs = {"brightness": ha_value}
        assert_dp = "2"

    mock_device.get_property.side_effect = lambda arg: device_dps[arg]
    mock_config = Mock()
    config = TuyaEntityConfig(mock_config, {"entity": "light", "dps": dps_config})
    light = TuyaLocalLight(mock_device, config)
    await light.async_turn_on(**call_kwargs)
    mock_device.async_set_properties.assert_called_once_with({assert_dp: expected_dps})


@pytest.mark.parametrize(
    ("brightness_range", "ha_value", "expected_dps", "step"),
    [
        ({"min": 0, "max": 6}, 1, 1, 1),
        ({"min": 0, "max": 255}, 1, 10, 10),
    ],
)
@pytest.mark.asyncio
async def test_async_turn_on_avoids_0_when_0_is_off(
    brightness_range, ha_value, expected_dps, step
):
    """Low non-zero HA brightness should clamp to the first non-off DP range value.

    Tests the regular brightness path (ATTR_BRIGHTNESS), as ATTR_WHITE is not expected
    to be used on a brightness only light, and was tested adequately above.
    """
    mock_device = AsyncMock()
    mock_device.get_property = Mock()

    dps_config = [
        {
            "id": "2",
            "name": "brightness",
            "type": "integer",
            "range": brightness_range,
            "mapping": [{"step": step}],
        },
    ]
    device_dps = {"2": brightness_range["max"]}
    call_kwargs = {"brightness": ha_value}

    mock_device.get_property.side_effect = lambda arg: device_dps[arg]
    mock_config = Mock()
    config = TuyaEntityConfig(mock_config, {"entity": "light", "dps": dps_config})
    light = TuyaLocalLight(mock_device, config)
    await light.async_turn_on(**call_kwargs)
    mock_device.async_set_properties.assert_called_once_with({"2": expected_dps})


@pytest.mark.asyncio
async def test_is_off_when_off_by_brightness():
    """Test that the light appears off when turned off by brightness."""
    mock_device = AsyncMock()
    mock_device.get_property = Mock()
    dps = {"1": 0}
    mock_device.get_property.side_effect = lambda arg: dps[arg]
    mock_config = Mock()
    config = TuyaEntityConfig(
        mock_config,
        {
            "entity": "light",
            "dps": [
                {
                    "id": "1",
                    "name": "brightness",
                    "type": "integer",
                    "range": {"min": 0, "max": 100},
                },
            ],
        },
    )
    light = TuyaLocalLight(mock_device, config)
    assert light.is_on is False
    assert light.brightness == 0


@pytest.mark.parametrize(
    ("rawtype", "invalid_value", "valid_value"),
    [
        ("hex", "ff  00", "ff0000"),
        ("base64", "a", "/wAA"),
    ],
)
@pytest.mark.asyncio
async def test_rgbhsv_invalid_colour_does_not_break_state_or_turn_on(
    rawtype, invalid_value, valid_value
):
    """Ignore malformed colour data without losing the switch"""
    mock_device = AsyncMock()
    mock_device.get_property = Mock()
    dps = {"1": True, "2": valid_value}
    mock_device.get_property.side_effect = lambda arg: dps[arg]
    config = TuyaEntityConfig(
        Mock(),
        {
            "entity": "light",
            "dps": [
                {"id": "1", "name": "switch", "type": "boolean"},
                {
                    "id": "2",
                    "name": "rgbhsv",
                    "type": rawtype,
                    "format": [{"name": name, "bytes": 1} for name in ("r", "g", "b")],
                },
            ],
        },
    )
    light = TuyaLocalLight(mock_device, config)

    dps["1"] = True
    dps["2"] = invalid_value
    assert light.hs_color is None
    assert light.is_on is True
    await light.async_turn_on(hs_color=(0, 100), brightness=255)
    mock_device.async_set_properties.assert_not_called()
    dps["1"] = False
    await light.async_turn_on(hs_color=(0, 100), brightness=255)
    mock_device.async_set_properties.assert_called_once_with({"1": True})


def _lsc_rgbcct_light_config():
    """The light entity from the real LSC strip config."""
    cfg = get_config("lsc_rgbcct_ledstrip")
    return next(e for e in cfg.all_entities() if e.entity == "light")


@pytest.mark.asyncio
async def test_init_entry_lsc_rgbcct_ledstrip(hass):
    """Test the LSC RGB+CCT LED strip uses a dedicated light class."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_TYPE: "lsc_rgbcct_ledstrip",
            CONF_DEVICE_ID: "dummy",
            CONF_PROTOCOL_VERSION: "auto",
        },
    )
    m_add_entities = Mock()
    m_device = AsyncMock()

    hass.data[DOMAIN] = {}
    hass.data[DOMAIN]["dummy"] = {}
    hass.data[DOMAIN]["dummy"]["device"] = m_device

    await async_setup_entry(hass, entry, m_add_entities)
    assert type(hass.data[DOMAIN]["dummy"]["light"]) is LSCRGBCCTLight
    m_add_entities.assert_called_once()


def test_lsc_rgbcct_light_reads_hs_color():
    """Test decoding HS color from DP61 paint data."""
    mock_device = Mock()
    payload = bytes([0x00, 0x01, 0x00, 0x00, 0x00, 0x00, 0x5A, 0x32, 0x64])
    dps = {
        "20": True,
        "61": base64.b64encode(payload).decode("ascii"),
    }
    mock_device.get_property.side_effect = lambda arg: dps.get(arg)
    light = LSCRGBCCTLight(mock_device, _lsc_rgbcct_light_config())

    assert light.color_mode == ColorMode.HS
    assert light.hs_color == (90, 50)
    assert light.brightness == 255


def test_lsc_rgbcct_light_reads_color_temp():
    """Test decoding white mode color temperature from DP61 paint data."""
    mock_device = Mock()
    payload = bytes([0x00, 0x00, 0x00, 0x00, 0x00, 0x64, 0x32, 0x00, 0x00])
    dps = {
        "20": True,
        "61": base64.b64encode(payload).decode("ascii"),
    }
    mock_device.get_property.side_effect = lambda arg: dps.get(arg)
    light = LSCRGBCCTLight(mock_device, _lsc_rgbcct_light_config())

    assert light.color_mode == ColorMode.COLOR_TEMP
    assert light.color_temp_kelvin == 4600
    assert light.brightness == 255


@pytest.mark.asyncio
async def test_lsc_rgbcct_light_turn_on_hs():
    """Test encoding HS color into DP61 paint data."""
    mock_device = AsyncMock()
    mock_device.get_property = Mock()
    payload = bytes([0x00, 0x00, 0x00, 0x14, 0x00, 0x64, 0x64, 0x64, 0x64])
    dps = {
        "20": False,
        "61": base64.b64encode(payload).decode("ascii"),
    }
    mock_device.get_property.side_effect = lambda arg: dps.get(arg)
    light = LSCRGBCCTLight(mock_device, _lsc_rgbcct_light_config())

    await light.async_turn_on(hs_color=(120, 75), brightness=128)

    mock_device.async_set_properties.assert_called_once()
    sent = mock_device.async_set_properties.call_args[0][0]
    assert sent["20"] is True
    decoded = base64.b64decode(sent["61"])
    assert decoded[1] == 0x01
    assert (decoded[5] << 8) | decoded[6] == 120
    assert decoded[7] == 75
    assert decoded[8] == 50


@pytest.mark.asyncio
async def test_lsc_rgbcct_light_turn_on_color_temp():
    """Test encoding color temperature into DP61 paint data."""
    mock_device = AsyncMock()
    mock_device.get_property = Mock()
    payload = bytes([0x00, 0x01, 0x00, 0x14, 0x00, 0x64, 0x64, 0x64, 0x64])
    dps = {
        "20": True,
        "61": base64.b64encode(payload).decode("ascii"),
    }
    mock_device.get_property.side_effect = lambda arg: dps.get(arg)
    light = LSCRGBCCTLight(mock_device, _lsc_rgbcct_light_config())

    await light.async_turn_on(color_temp_kelvin=4600, brightness=255)

    mock_device.async_set_properties.assert_called_once()
    sent = mock_device.async_set_properties.call_args[0][0]
    decoded = base64.b64decode(sent["61"])
    assert decoded == bytes([0x00, 0x00, 0x00, 0x14, 0x00, 100, 50])


def _lsc_light(dps):
    mock_device = AsyncMock()
    mock_device.get_property = Mock(side_effect=lambda arg: dps.get(arg))
    return mock_device, LSCRGBCCTLight(mock_device, _lsc_rgbcct_light_config())


def _b64(*values):
    return base64.b64encode(bytes(values)).decode("ascii")


def test_lsc_rgbcct_light_reads_short_white_packet():
    """The strip reports white mode as 7 bytes: brightness, colour temp."""
    _, light = _lsc_light({"20": True, "61": _b64(0, 0, 0, 20, 0, 50, 0)})

    assert light.color_mode == ColorMode.COLOR_TEMP
    assert light.brightness == 128
    assert light.color_temp_kelvin == 2700
    assert light.hs_color is None


def test_lsc_rgbcct_light_reads_cool_white_packet():
    """Colour temperature 100 % is the coolest white."""
    _, light = _lsc_light({"20": True, "61": _b64(0, 0, 0, 20, 0, 10, 100)})

    assert light.brightness == 26
    assert light.color_temp_kelvin == 6500


def test_lsc_rgbcct_light_ignores_truncated_packets():
    """A colour packet shorter than 9 bytes, or a white one shorter than 7,
    is not decoded."""
    _, light = _lsc_light({"20": True, "61": _b64(0, 1, 0, 20, 0, 0, 240)})
    assert light.color_mode == ColorMode.UNKNOWN
    assert light.brightness is None
    assert light.hs_color is None

    _, light = _lsc_light({"20": True, "61": _b64(0, 0, 0, 20, 0, 50)})
    assert light.color_mode == ColorMode.UNKNOWN
    assert light.color_temp_kelvin is None


@pytest.mark.asyncio
async def test_lsc_rgbcct_light_turn_on_without_settings_only_switches_on():
    """Turning on without settings keeps the strip's own last setting."""
    mock_device, light = _lsc_light({"20": False, "61": _b64(0, 0, 0, 20, 0, 50, 0)})

    await light.async_turn_on()

    mock_device.async_set_properties.assert_called_once_with({"20": True})


@pytest.mark.asyncio
async def test_lsc_rgbcct_light_turn_on_without_settings_when_on():
    """Turning on an already-on strip without settings sends nothing."""
    mock_device, light = _lsc_light({"20": True, "61": _b64(0, 0, 0, 20, 0, 50, 0)})

    await light.async_turn_on()

    mock_device.async_set_properties.assert_not_called()


@pytest.mark.asyncio
async def test_lsc_rgbcct_light_brightness_in_white_mode():
    """Brightness alone in white mode keeps the colour temperature."""
    mock_device, light = _lsc_light({"20": True, "61": _b64(0, 0, 0, 20, 0, 100, 100)})

    await light.async_turn_on(brightness=128)

    sent = mock_device.async_set_properties.call_args[0][0]
    assert base64.b64decode(sent["61"]) == bytes([0, 0, 0, 20, 0, 50, 100])
    assert "20" not in sent


@pytest.mark.asyncio
async def test_lsc_rgbcct_light_brightness_in_colour_mode():
    """Brightness alone in colour mode keeps hue and saturation."""
    mock_device, light = _lsc_light(
        {"20": True, "61": _b64(0, 1, 0, 20, 0, 0, 240, 100, 100)}
    )

    await light.async_turn_on(brightness=128)

    sent = mock_device.async_set_properties.call_args[0][0]
    assert base64.b64decode(sent["61"]) == bytes([0, 1, 0, 20, 0, 0, 240, 100, 50])


@pytest.mark.asyncio
async def test_lsc_rgbcct_light_colour_from_short_white_packet():
    """Switching from a 7-byte white packet to colour sends 9 bytes."""
    mock_device, light = _lsc_light({"20": True, "61": _b64(0, 0, 0, 20, 0, 50, 0)})

    await light.async_turn_on(hs_color=(300, 80))

    sent = mock_device.async_set_properties.call_args[0][0]
    # brightness is kept from the white setting (50 %)
    assert base64.b64decode(sent["61"]) == bytes([0, 1, 0, 20, 0, 1, 44, 80, 50])


@pytest.mark.asyncio
async def test_lsc_rgbcct_light_turn_on_without_paint_data():
    """Without any DP61 value yet, a default header is used."""
    mock_device, light = _lsc_light({"20": False})

    await light.async_turn_on(color_temp_kelvin=2700, brightness=1)

    sent = mock_device.async_set_properties.call_args[0][0]
    assert sent["20"] is True
    # brightness never goes below 1 %
    assert base64.b64decode(sent["61"]) == bytes([0, 0, 0, 20, 0, 1, 0])


def test_lsc_rgbcct_light_reads_app_colour_mode():
    """The Smart Life app sends colours with mode 2; same layout as mode 1."""
    _, light = _lsc_light({"20": True, "61": _b64(0, 2, 0, 20, 0, 1, 14, 75, 98)})

    assert light.color_mode == ColorMode.HS
    assert light.hs_color == (270, 75)
    assert light.brightness == 250
    assert light.color_temp_kelvin is None


@pytest.mark.asyncio
async def test_lsc_rgbcct_light_brightness_after_app_colour():
    """Brightness alone after an app colour keeps the hue, sends mode 1."""
    mock_device, light = _lsc_light(
        {"20": True, "61": _b64(0, 2, 0, 20, 0, 1, 14, 75, 98)}
    )

    await light.async_turn_on(brightness=128)

    sent = mock_device.async_set_properties.call_args[0][0]
    assert base64.b64decode(sent["61"]) == bytes([0, 1, 0, 20, 0, 1, 14, 75, 50])


def test_lsc_rgbcct_light_white_state_from_status_dps():
    """Without DP61 (after a restart), white state comes from DP21 + DP24."""
    _, light = _lsc_light({"20": True, "21": "white", "24": "01f400000000"})

    assert light.color_mode == ColorMode.COLOR_TEMP
    assert light.brightness == 128
    assert light.color_temp_kelvin == 2700


def test_lsc_rgbcct_light_colour_state_from_status_dps():
    """Without DP61, colour state comes from DP21 + DP24 (h, s, v)."""
    _, light = _lsc_light({"20": True, "21": "colour", "24": "010e02ee03d4"})

    assert light.color_mode == ColorMode.HS
    assert light.hs_color == (270, 75)
    assert light.brightness == 250


def test_lsc_rgbcct_light_hue_360_from_status_dps():
    """Tuya hue runs 0-360; 360 is red, the same as 0."""
    _, light = _lsc_light({"20": True, "21": "colour", "24": "016803e803e8"})

    assert light.hs_color == (0, 100)


def test_lsc_rgbcct_light_dp61_wins_over_status_dps():
    """When DP61 is known it is used, not DP21/DP24."""
    _, light = _lsc_light(
        {
            "20": True,
            "21": "white",
            "24": "03e803e80000",
            "61": _b64(0, 0, 0, 20, 0, 50, 0),
        }
    )

    assert light.brightness == 128
    assert light.color_temp_kelvin == 2700


def test_lsc_rgbcct_light_scene_mode_is_unknown():
    """Scene and music modes have no colour state."""
    _, light = _lsc_light({"20": True, "21": "scene", "24": "007803e803e8"})

    assert light.color_mode == ColorMode.UNKNOWN
    assert light.brightness is None


@pytest.mark.asyncio
async def test_lsc_rgbcct_light_brightness_from_status_dps():
    """Brightness alone after a restart keeps the white from DP21 + DP24."""
    mock_device, light = _lsc_light({"20": True, "21": "white", "24": "03e803e80000"})

    await light.async_turn_on(brightness=128)

    sent = mock_device.async_set_properties.call_args[0][0]
    assert base64.b64decode(sent["61"]) == bytes([0, 0, 0, 20, 0, 50, 100])


@pytest.mark.asyncio
async def test_lsc_rgbcct_light_white_only_through_paint_data():
    """White is sent through DP61 only: the strip ignores DP22/DP23 and
    reads DP24 as HSV colour."""
    mock_device, light = _lsc_light({"20": True, "21": "colour", "24": "00f003e803e8"})

    await light.async_turn_on(color_temp_kelvin=6500)

    sent = mock_device.async_set_properties.call_args[0][0]
    assert set(sent) == {"61"}
    assert base64.b64decode(sent["61"]) == bytes([0, 0, 0, 20, 0, 100, 100])


def test_lsc_rgbcct_light_effects_from_color_mode():
    """Scene and music stay available as effects through DP21."""
    _, light = _lsc_light({"20": True, "21": "scene", "24": "007803e803e8"})

    assert set(light.effect_list) == {"Scene", "Music", "off"}
    assert light.effect == "Scene"


@pytest.mark.asyncio
async def test_lsc_rgbcct_light_turn_on_effect():
    """An effect alone is set through DP21, as for other lights."""
    mock_device, light = _lsc_light({"20": True, "21": "white", "24": "03e803e80000"})

    await light.async_turn_on(effect="Music")

    mock_device.async_set_properties.assert_called_once_with({"21": "music"})


def test_light_for_config_without_paint_data():
    """Lights without a paint_data dp keep the generic light class."""
    config = TuyaEntityConfig(
        Mock(),
        {"entity": "light", "dps": [{"id": "1", "name": "switch", "type": "boolean"}]},
    )

    assert type(_light_for_config(Mock(), config)) is TuyaLocalLight
