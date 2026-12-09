"""
Setup for different kinds of Tuya light devices
"""

import logging
from struct import error as StructError
from struct import pack, unpack

import homeassistant.util.color as color_util
from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_EFFECT,
    ATTR_HS_COLOR,
    ATTR_WHITE,
    EFFECT_OFF,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)

from .device import TuyaLocalDevice
from .entity import TuyaLocalEntity
from .helpers.config import async_tuya_setup_platform
from .helpers.device_config import TuyaEntityConfig

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, config_entry, async_add_entities):
    config = {**config_entry.data, **config_entry.options}
    await async_tuya_setup_platform(
        hass,
        async_add_entities,
        config,
        "light",
        _light_for_config,
    )


def _light_for_config(device, config):
    """Create the light entity, choosing the class from the dps in config."""
    if config.find_dps("paint_data"):
        return LSCRGBCCTLight(device, config)
    return TuyaLocalLight(device, config)


def _ha_brightness_to_dp_value(ha_brightness, dp_range):
    """Convert HA brightness to a clamped device DP value."""
    if ha_brightness == 1 and dp_range[0] != 0:
        return dp_range[0]

    dp_value = color_util.brightness_to_value(dp_range, ha_brightness)
    return max(dp_range[0], dp_value)


class TuyaLocalLight(TuyaLocalEntity, LightEntity):
    """Representation of a Tuya WiFi-connected light."""

    def __init__(self, device: TuyaLocalDevice, config: TuyaEntityConfig):
        """
        Initialize the light.
        Args:
            device (TuyaLocalDevice): The device API instance.
            config (TuyaEntityConfig): The configuration for this entity.
        """
        super().__init__()
        dps_map = self._init_begin(device, config)
        self._switch_dps = dps_map.pop("switch", None)
        self._brightness_dps = dps_map.pop("brightness", None)
        self._color_mode_dps = dps_map.pop("color_mode", None)
        self._color_temp_dps = dps_map.pop("color_temp", None)
        self._rgbhsv_dps = dps_map.pop("rgbhsv", None)
        self._named_color_dps = dps_map.pop("named_color", None)
        self._effect_dps = dps_map.pop("effect", None)
        self._init_end(dps_map)

        # Set min and max color temp
        if self._color_temp_dps:
            range_set = False
            m = self._color_temp_dps._find_map_for_dps(0, self._device)
            if m:
                tr = m.get("target_range")
                if tr:
                    # Target range can be inverted, so use min/max functions to ensure correct order
                    self._attr_min_color_temp_kelvin = min(tr.get("min"), tr.get("max"))
                    self._attr_max_color_temp_kelvin = max(tr.get("min"), tr.get("max"))
                    range_set = True
            if not range_set:
                r = self._color_temp_dps.range(self._device)
                if r:
                    # For lights that use K natively, use range
                    self._attr_min_color_temp_kelvin = r[0]
                    self._attr_max_color_temp_kelvin = r[1]

    @property
    def supported_color_modes(self):
        """Return the supported color modes for this light."""
        if self._color_mode_dps:
            return {
                ColorMode(mode)
                for mode in self._color_mode_dps.values(self._device)
                if mode and hasattr(ColorMode, mode.upper())
            }
        else:
            try:
                mode = ColorMode(self.color_mode)
                if mode and mode != ColorMode.UNKNOWN:
                    return {mode}
            except ValueError:
                _LOGGER.warning(
                    "%s/%s: Unrecognised color mode %s ignored",
                    self._config._device.config,
                    self.name or "light",
                    self.color_mode,
                )

    @property
    def supported_features(self):
        """Return the supported features for this light."""
        if self.effect_list:
            return LightEntityFeature.EFFECT
        else:
            return LightEntityFeature(0)

    @property
    def color_mode(self):
        """Return the color mode of the light"""
        from_dp = self.raw_color_mode
        if from_dp:
            return from_dp

        if self._rgbhsv_dps:
            return ColorMode.HS
        elif self._named_color_dps:
            return ColorMode.HS
        elif self._color_temp_dps:
            return ColorMode.COLOR_TEMP
        elif self._brightness_dps:
            return ColorMode.BRIGHTNESS
        elif self._switch_dps:
            return ColorMode.ONOFF
        else:
            return ColorMode.UNKNOWN

    @property
    def raw_color_mode(self):
        """Return the color_mode as set from the dps."""
        if self._color_mode_dps:
            mode = self._color_mode_dps.get_value(self._device)
            if mode and hasattr(ColorMode, mode.upper()):
                return ColorMode(mode)

    @property
    def color_temp_kelvin(self):
        """Return the color temperature in kelvin."""
        if self._color_temp_dps and self.color_mode != ColorMode.HS:
            return self._color_temp_dps.get_value(self._device)

    @property
    def is_on(self):
        """Return the current state."""
        if self._switch_dps:
            return self._switch_dps.get_value(self._device)
        elif self._brightness_dps:
            b = self.brightness
            return isinstance(b, int) and b > 0
        elif self._effect_dps and "off" in self._effect_dps.values(self._device):
            return self._effect_dps.get_value(self._device) != "off"
        else:
            # There shouldn't be lights without control, but if there are,
            # assume always on if they are responding
            return self.available

    def _brightness_control_by_hsv(self, target_mode=None):
        """Return whether brightness is controlled by HSV."""
        v_available = self._rgbhsv_dps and "v" in self._rgbhsv_dps.format["names"]
        b_available = self._brightness_dps is not None
        current_raw_mode = target_mode or self.raw_color_mode
        current_mode = target_mode or self.color_mode

        if current_raw_mode == ColorMode.HS and v_available:
            return True
        if current_raw_mode is None and current_mode == ColorMode.HS and v_available:
            return True
        if b_available:
            return False
        return v_available

    @property
    def brightness(self):
        """Get the current brightness of the light"""
        if self._brightness_control_by_hsv():
            return self._hsv_brightness
        return self._white_brightness

    @property
    def _effective_brightness_range(self):
        """Get the effective brightness range of the light"""
        if self._brightness_dps:
            r = self._brightness_dps.range(self._device)
            if r:
                if self._switch_dps is None and r[0] == 0:
                    # If the light has no switch, and the brightness range starts
                    # at 0, the effective minimum brightness is 1
                    return (self._brightness_dps.step(self._device, False), r[1])
                return r

    @property
    def _white_brightness(self):
        if self._brightness_dps:
            r = self._effective_brightness_range
            val = self._brightness_dps.get_value(self._device)
            if r and val:
                val = color_util.value_to_brightness(r, val)
            return val

    @property
    def _unpacked_rgbhsv(self):
        """Get the unpacked rgbhsv data"""
        if self._rgbhsv_dps:
            color = self._rgbhsv_dps.decoded_value(self._device)
            fmt = self._rgbhsv_dps.format
            if fmt and color:
                try:
                    vals = unpack(fmt.get("format"), color)
                    idx = 0
                    rgbhsv = {}
                    for v in vals:
                        # HA range: s = 0-100, rgbv = 0-255, h = 0-360
                        n = fmt["names"][idx]
                        r = fmt["ranges"][idx]
                        mx = r["max"]
                        scale = 1
                        if n == "h":
                            scale = 360 / mx
                        elif n == "s":
                            scale = 100 / mx
                        elif n in ["v", "r", "g", "b"]:
                            scale = 255 / mx

                        rgbhsv[n] = round(scale * v)
                        idx += 1

                    return rgbhsv
                except StructError as e:
                    _LOGGER.warning(
                        "%s/%s: Failed to unpack rgbhsv data: %s",
                        self._config._device.config,
                        self.name or "light",
                        e,
                    )

        elif self._named_color_dps:
            colour = self._named_color_dps.get_value(self._device)
            if colour:
                rgb = color_util.color_name_to_rgb(colour)
                return {"r": rgb[0], "g": rgb[1], "b": rgb[2]}

    @property
    def _hsv_brightness(self):
        """Get the colour mode brightness from the light"""
        rgbhsv = self._unpacked_rgbhsv
        if rgbhsv:
            return rgbhsv.get("v", self._white_brightness)
        return self._white_brightness

    @property
    def hs_color(self):
        """Get the current hs color of the light"""
        rgbhsv = self._unpacked_rgbhsv
        if rgbhsv:
            if "h" in rgbhsv and "s" in rgbhsv:
                hs = (rgbhsv["h"], rgbhsv["s"])
            else:
                r = rgbhsv.get("r")
                g = rgbhsv.get("g")
                b = rgbhsv.get("b")
                hs = color_util.color_RGB_to_hs(r, g, b)
            return hs

    @property
    def effect_list(self):
        """Return the list of valid effects for the light"""
        if self._effect_dps:
            return self._effect_dps.values(self._device)
        elif self._color_mode_dps:
            effects = [
                effect
                for effect in self._color_mode_dps.values(self._device)
                if effect and not hasattr(ColorMode, effect.upper())
            ]
            effects.append(EFFECT_OFF)
            return effects

    @property
    def effect(self):
        """Return the current effect setting of this light"""
        if self._effect_dps:
            return self._effect_dps.get_value(self._device)
        elif self._color_mode_dps:
            mode = self._color_mode_dps.get_value(self._device)
            if mode and not hasattr(ColorMode, mode.upper()):
                return mode
            return EFFECT_OFF

    def named_color_from_hsv(self, hs, brightness):
        """Get the named color from the rgb value"""
        if self._named_color_dps:
            palette = self._named_color_dps.values(self._device)
            xy = color_util.color_hs_to_xy(*hs)
            distance = float("inf")
            best_match = None
            for entry in palette:
                rgb = color_util.color_name_to_rgb(entry)
                xy_entry = color_util.color_RGB_to_xy(*rgb)
                d = color_util.get_distance_between_two_points(
                    color_util.XYPoint(*xy),
                    color_util.XYPoint(*xy_entry),
                )
                if d < distance:
                    distance = d
                    best_match = entry
            return best_match

    async def async_turn_on(self, **params):
        settings = {}
        color_mode = None
        _LOGGER.debug("Light turn_on: %s", params)
        if self._color_mode_dps and ATTR_WHITE in params:
            if self.color_mode != ColorMode.WHITE:
                color_mode = ColorMode.WHITE
            if ATTR_BRIGHTNESS not in params and self._brightness_dps:
                bright = params.get(ATTR_WHITE)
                r = self._effective_brightness_range
                if r:
                    bright = _ha_brightness_to_dp_value(bright, r)

                _LOGGER.info(
                    "%s setting white brightness to %d", self._config.config_id, bright
                )
                settings = {
                    **settings,
                    **self._brightness_dps.get_values_to_set(
                        self._device,
                        bright,
                        settings,
                    ),
                }
        elif self._color_temp_dps and ATTR_COLOR_TEMP_KELVIN in params:
            if self.color_mode != ColorMode.COLOR_TEMP:
                color_mode = ColorMode.COLOR_TEMP

            color_temp = params.get(ATTR_COLOR_TEMP_KELVIN)
            # Light groups use the widest range from the lights in the
            # group, so we are expected to silently handle out of range values
            if color_temp < self.min_color_temp_kelvin:
                color_temp = self.min_color_temp_kelvin
            if color_temp > self.max_color_temp_kelvin:
                color_temp = self.max_color_temp_kelvin

            _LOGGER.info(
                "%s setting color temp to %d", self._config.config_id, color_temp
            )
            settings = {
                **settings,
                **self._color_temp_dps.get_values_to_set(
                    self._device,
                    color_temp,
                    settings,
                ),
            }
        elif self._rgbhsv_dps and (
            ATTR_HS_COLOR in params
            or (ATTR_BRIGHTNESS in params and self._brightness_control_by_hsv())
        ):
            if self.color_mode != ColorMode.HS:
                color_mode = ColorMode.HS

            hs = params.get(ATTR_HS_COLOR, self.hs_color or (0, 0))
            brightness = params.get(ATTR_BRIGHTNESS, self.brightness or 255)
            fmt = self._rgbhsv_dps.format
            if hs and fmt:
                rgb = color_util.color_hsv_to_RGB(*hs, brightness / 2.55)
                rgbhsv = {
                    "r": rgb[0],
                    "g": rgb[1],
                    "b": rgb[2],
                    "h": hs[0],
                    "s": hs[1],
                    "v": brightness,
                }
                _LOGGER.debug(
                    "Setting color as R:%d,G:%d,B:%d,H:%d,S:%d,V:%d",
                    rgb[0],
                    rgb[1],
                    rgb[2],
                    hs[0],
                    hs[1],
                    brightness,
                )

                current = self._unpacked_rgbhsv
                if current:
                    ordered = []
                    idx = 0
                    for n in fmt["names"]:
                        if n in rgbhsv:
                            r = fmt["ranges"][idx]
                            scale = 1
                            if n == "s":
                                scale = r["max"] / 100
                            elif n == "h":
                                scale = r["max"] / 360
                            else:
                                scale = r["max"] / 255
                            val = round(rgbhsv[n] * scale)
                            if val < r["min"]:
                                _LOGGER.warning(
                                    "%s/%s: Color data %s=%d constrained to be above %d",
                                    self._config._device.config,
                                    self.name or "light",
                                    n,
                                    val,
                                    r["min"],
                                )
                                val = r["min"]
                        else:
                            val = current[n]
                        ordered.append(val)
                        idx += 1
                    binary = pack(fmt["format"], *ordered)
                    encoded = self._rgbhsv_dps.encode_value(binary)
                    _LOGGER.info(
                        "%s setting color to %s", self._config.config_id, encoded
                    )
                    settings = {
                        **settings,
                        **self._rgbhsv_dps.get_values_to_set(
                            self._device,
                            encoded,
                            settings,
                        ),
                    }
        elif self._named_color_dps and ATTR_HS_COLOR in params:
            if self.color_mode != ColorMode.HS:
                color_mode = ColorMode.HS
            hs = params.get(ATTR_HS_COLOR, self.hs_color or (0, 0))
            brightness = params.get(ATTR_BRIGHTNESS, self.brightness or 255)
            best_match = self.named_color_from_hsv(hs, brightness)
            _LOGGER.debug("Setting color to %s", best_match)
            if best_match:
                _LOGGER.info(
                    "%s setting named color to %s", self._config.config_id, best_match
                )
                settings = {
                    **settings,
                    **self._named_color_dps.get_values_to_set(
                        self._device,
                        best_match,
                        settings,
                    ),
                }
        if self._color_mode_dps:
            if color_mode:
                _LOGGER.info(
                    "%s auto setting color mode to %s",
                    self._config.config_id,
                    color_mode,
                )
                settings = {
                    **settings,
                    **self._color_mode_dps.get_values_to_set(
                        self._device,
                        color_mode,
                        settings,
                    ),
                }
            elif not self._effect_dps:
                effect = params.get(ATTR_EFFECT)
                if effect and effect != self.effect:
                    if effect == EFFECT_OFF:
                        # Turn off the effect. Ideally this should keep the
                        # previous mode, but since the mode is shared with
                        # effect, use the default, or first in the list
                        effect = (
                            self._color_mode_dps.default
                            or self._color_mode_dps.values(self._device)[0]
                        )
                    _LOGGER.info(
                        "%s emulating effect using color mode of %s",
                        self._config.config_id,
                        effect,
                    )
                    settings = {
                        **settings,
                        **self._color_mode_dps.get_values_to_set(
                            self._device,
                            effect,
                            settings,
                        ),
                    }

        if (
            ATTR_BRIGHTNESS in params
            and not self._brightness_control_by_hsv(color_mode)
            and self._brightness_dps
        ):
            bright = params.get(ATTR_BRIGHTNESS)

            r = self._effective_brightness_range
            if r:
                bright = _ha_brightness_to_dp_value(bright, r)
            _LOGGER.info("%s setting brightness to %d", self._config.config_id, bright)
            settings = {
                **settings,
                **self._brightness_dps.get_values_to_set(
                    self._device,
                    bright,
                    settings,
                ),
            }

        if self._effect_dps:
            effect = params.get(ATTR_EFFECT, None)
            if effect:
                _LOGGER.info("%s setting effect to %s", self._config.config_id, effect)
                settings = {
                    **settings,
                    **self._effect_dps.get_values_to_set(
                        self._device,
                        effect,
                        settings,
                    ),
                }

        # On packed dps where switch / brightness / effect all share the same
        # dp id (e.g. dp 51 with different masks), the original `id not in
        # settings` check incorrectly skipped the switch-on merge once any
        # other masked sub-field had populated settings. For masked dps it's
        # always safe to merge — get_values_to_set with pending_map=settings
        # will OR onto the existing pending value.
        if (
            self._switch_dps
            and not self._switch_dps.readonly
            and not self.is_on
            and (
                self._switch_dps.mask is not None or self._switch_dps.id not in settings
            )
        ):
            _LOGGER.info("%s turning light on", self._config.config_id)
            settings = settings | self._switch_dps.get_values_to_set(
                self._device, True, settings
            )
        elif (
            self._brightness_dps
            and not self.is_on
            and (
                self._brightness_dps.mask is not None
                or self._brightness_dps.id not in settings
            )
        ):
            bright = 255
            r = self._effective_brightness_range
            if r:
                bright = color_util.brightness_to_value(r, bright)
            _LOGGER.info(
                "%s turning light on to brightness %d",
                self._config.config_id,
                bright,
            )
            settings = settings | self._brightness_dps.get_values_to_set(
                self._device, bright, settings
            )
        elif (
            self._effect_dps
            and not self.is_on
            and "off" in self._effect_dps.values(self._device)
            and (
                self._effect_dps.mask is not None or self._effect_dps.id not in settings
            )
        ):
            # Special case for lights with effect that has off state, but no switch or brightness
            on_value = self._effect_dps.default
            if on_value is None and "on" in self._effect_dps.values(self._device):
                on_value = "on"
            if on_value:
                _LOGGER.info(
                    "%s turning light on using %s effect",
                    self._config.config_id,
                    on_value,
                )
                settings = settings | self._effect_dps.get_values_to_set(
                    self._device, on_value, settings
                )
        if settings:
            await self._device.async_set_properties(settings)

    async def async_turn_off(self):
        if self._switch_dps and not self._switch_dps.readonly:
            _LOGGER.info("%s turning light off", self._config.config_id)
            await self._switch_dps.async_set_value(self._device, False)
        elif self._brightness_dps:
            _LOGGER.info(
                "%s turning light off by setting brightness to 0",
                self._config.config_id,
            )
            await self._brightness_dps.async_set_value(self._device, 0)
        elif self._effect_dps and "off" in self._effect_dps.values(self._device):
            # off by effect
            _LOGGER.info("%s turning light off using effect", self._config.config_id)
            await self._effect_dps.async_set_value(self._device, "off")
        else:
            raise NotImplementedError()


class LSCRGBCCTLight(TuyaLocalLight):
    """Light controlled through a paint data dp (LSC RGBIC+CCTIC LED strip).

    Used for lights whose config has a paint_data dp. The LSC strip ignores
    writes to DP22 (brightness) and DP23 (colour temperature) and reads
    anything written to DP24 as HSV colour, so white can only be set through
    DP61 (paint data, base64). Its length depends on the mode:

    colour (9 bytes): 00 01 00 14 00 HH HH SS VV   (the app also uses mode 02)
        hue (2 bytes, 0-359), saturation (0-100), brightness (0-100)
    white (7 bytes):  00 00 00 14 00 BB TT
        brightness (0-100), colour temperature (0 = warm, 100 = cool)

    The strip accepts a 9-byte white packet, but reports the 7-byte form a
    few seconds later, so both lengths must be read.

    The strip leaves DP61 out of its status, so after a restart or reconnect
    the state is read from the color_mode dp (DP21: white/colour) and the
    rgbhsv dp (DP24, hex), which the strip reports in both modes: colour as
    HHHH SSSS VVVV (hue 0-360, saturation and value 0-1000), white as
    BBBB TTTT 0000 (brightness and temperature 0-1000). DP61 is used again as
    soon as the strip reports it.

    Effects (scene, music) are left to TuyaLocalLight, through DP21.
    """

    MODE_WHITE = 0x00
    MODE_COLOUR = 0x01  # sent by this integration
    # The Smart Life app also sends mode 0x02 for colours, same layout
    COLOUR_MODES = (0x01, 0x02)
    WHITE_LENGTH = 7
    COLOUR_LENGTH = 9
    DEFAULT_HEADER = bytes([0x00, 0x00, 0x00, 0x14, 0x00])
    MIN_KELVIN = 2700
    MAX_KELVIN = 6500

    def __init__(self, device: TuyaLocalDevice, config: TuyaEntityConfig):
        super().__init__(device, config)
        self._paint_data_dps = config.find_dps("paint_data")
        self._attr_min_color_temp_kelvin = self.MIN_KELVIN
        self._attr_max_color_temp_kelvin = self.MAX_KELVIN
        self._attr_supported_color_modes = {ColorMode.COLOR_TEMP, ColorMode.HS}

    def _paint_data(self):
        """Return the current DP61 bytes, or an equivalent packet rebuilt
        from DP21/DP24, or None if neither is usable."""
        data = None
        if self._paint_data_dps:
            data = self._paint_data_dps.decoded_value(self._device)
        if data:
            if len(data) >= self.COLOUR_LENGTH and data[1] in self.COLOUR_MODES:
                return data
            if len(data) >= self.WHITE_LENGTH and data[1] == self.MODE_WHITE:
                return data
        return self._status_data()

    def _status_data(self):
        """Rebuild a DP61-style packet from DP21 (mode) and DP24 (data)."""
        if not self._color_mode_dps or not self._rgbhsv_dps:
            return None
        mode = self._device.get_property(self._color_mode_dps.id)
        raw = self._rgbhsv_dps.decoded_value(self._device)
        if not raw:
            return None
        if mode == "colour" and len(raw) >= 6:
            h = int.from_bytes(raw[0:2], "big") % 360  # Tuya hue is 0-360
            s = min(100, round(int.from_bytes(raw[2:4], "big") / 10))
            v = min(100, round(int.from_bytes(raw[4:6], "big") / 10))
            return self.DEFAULT_HEADER[0:1] + bytes(
                [self.MODE_COLOUR, *self.DEFAULT_HEADER[2:5], h >> 8, h & 0xFF, s, v]
            )
        if mode == "white" and len(raw) >= 4:
            b = min(100, round(int.from_bytes(raw[0:2], "big") / 10))
            t = min(100, round(int.from_bytes(raw[2:4], "big") / 10))
            return self.DEFAULT_HEADER[0:1] + bytes(
                [self.MODE_WHITE, *self.DEFAULT_HEADER[2:5], b, t]
            )
        return None

    def _header(self, data):
        """Bytes 0-4 of a packet, keeping the device's own values if known."""
        if data:
            return bytes(data[0:5])
        return self.DEFAULT_HEADER

    @staticmethod
    def _percent(brightness):
        """HA brightness (0-255) to device percent (1-100)."""
        return max(1, min(100, round(brightness * 100 / 255)))

    @property
    def supported_color_modes(self):
        return self._attr_supported_color_modes

    @property
    def color_mode(self):
        """Return the color mode of the light."""
        data = self._paint_data()
        if data is None:
            return ColorMode.UNKNOWN
        if data[1] in self.COLOUR_MODES:
            return ColorMode.HS
        return ColorMode.COLOR_TEMP

    @property
    def brightness(self):
        """Get the current brightness of the light."""
        data = self._paint_data()
        if data is None:
            return None
        if data[1] in self.COLOUR_MODES:
            return round(data[8] * 255 / 100)
        return round(data[5] * 255 / 100)

    @property
    def color_temp_kelvin(self):
        """Return the color temperature in kelvin."""
        data = self._paint_data()
        if data is None or data[1] != self.MODE_WHITE:
            return None
        ct_percent = min(100, data[6])
        return round(
            self.MIN_KELVIN + ct_percent / 100 * (self.MAX_KELVIN - self.MIN_KELVIN)
        )

    @property
    def hs_color(self):
        """Get the current hs color of the light."""
        data = self._paint_data()
        if data is None or data[1] not in self.COLOUR_MODES:
            return None
        return ((data[5] << 8) | data[6], data[7])

    def _colour_packet(self, data, hs, brightness):
        """Build a 9-byte colour packet."""
        header = self._header(data)
        h = int(hs[0]) % 360
        s = max(0, min(100, int(hs[1])))
        return bytes(
            [
                header[0],
                self.MODE_COLOUR,
                *header[2:5],
                (h >> 8) & 0xFF,
                h & 0xFF,
                s,
                self._percent(brightness),
            ]
        )

    def _white_packet(self, data, kelvin, brightness):
        """Build a 7-byte white packet."""
        header = self._header(data)
        ct = round(
            (kelvin - self.MIN_KELVIN) / (self.MAX_KELVIN - self.MIN_KELVIN) * 100
        )
        ct = max(0, min(100, ct))
        return bytes(
            [
                header[0],
                self.MODE_WHITE,
                *header[2:5],
                self._percent(brightness),
                ct,
            ]
        )

    async def async_turn_on(self, **params):
        """Turn on the light with specified parameters."""
        if ATTR_EFFECT in params and not (
            {ATTR_HS_COLOR, ATTR_COLOR_TEMP_KELVIN, ATTR_BRIGHTNESS} & params.keys()
        ):
            # Effects are emulated through the color_mode dp, as before
            await super().async_turn_on(**params)
            return

        data = self._paint_data()
        packet = None

        if ATTR_HS_COLOR in params:
            brightness = params.get(ATTR_BRIGHTNESS, self.brightness or 255)
            packet = self._colour_packet(data, params[ATTR_HS_COLOR], brightness)

        elif ATTR_COLOR_TEMP_KELVIN in params:
            brightness = params.get(ATTR_BRIGHTNESS, self.brightness or 255)
            packet = self._white_packet(
                data, params[ATTR_COLOR_TEMP_KELVIN], brightness
            )

        elif ATTR_BRIGHTNESS in params:
            brightness = params[ATTR_BRIGHTNESS]
            if data is not None and data[1] in self.COLOUR_MODES:
                packet = self._colour_packet(data, self.hs_color, brightness)
            else:
                packet = self._white_packet(
                    data, self.color_temp_kelvin or self.MAX_KELVIN, brightness
                )

        settings = {}
        if packet is not None and self._paint_data_dps:
            settings = self._paint_data_dps.get_values_to_set(
                self._device, self._paint_data_dps.encode_value(packet)
            )

        # Without colour or brightness, only switch on: the strip keeps its
        # last colour/white setting itself.
        if self._switch_dps and not self.is_on:
            settings.update(
                self._switch_dps.get_values_to_set(self._device, True, settings)
            )

        if settings:
            await self._device.async_set_properties(settings)

    async def async_turn_off(self):
        """Turn off the light."""
        if self._switch_dps:
            await self._switch_dps.async_set_value(self._device, False)
        else:
            await super().async_turn_off()
