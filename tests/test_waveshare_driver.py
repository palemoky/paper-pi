"""Tests for the Waveshare driver adapter and the vendored epd7in5_V2 driver.

The GPIO/SPI layer (epdconfig) is replaced by a recorder, so the tests see
exactly what would go out on the wire without any hardware.
"""

import importlib
import os
import subprocess
import sys
import types

import pytest
from PIL import Image

EPDCONFIG = "src.lib.waveshare_epd.epdconfig"
EPD_MODULE = "src.lib.waveshare_epd.epd7in5_V2"
DC_PIN = 25


class Wire:
    """Stands in for epdconfig and records every SPI byte with its DC level."""

    def __init__(self):
        self.sent: list[tuple[int, int]] = []  # (dc, byte); dc 0 = command, 1 = data
        self.bulk_writes = 0
        self.single_data_writes = 0
        self.busy_level = 1  # 1 = ready, 0 = busy
        self.power_cut = False
        self._dc = 0

    def as_module(self) -> types.SimpleNamespace:
        return types.SimpleNamespace(
            RST_PIN=17,
            DC_PIN=DC_PIN,
            CS_PIN=8,
            BUSY_PIN=24,
            digital_write=self._digital_write,
            digital_read=lambda pin: self.busy_level,
            spi_writebyte=self._write_single,
            SPI=types.SimpleNamespace(writebytes2=self._write_bulk),
            delay_ms=lambda ms: None,
            module_init=lambda: 0,
            module_exit=self._module_exit,
        )

    def _digital_write(self, pin, value):
        if pin == DC_PIN:
            self._dc = value

    def _write_single(self, data):
        self.single_data_writes += self._dc
        self.sent.append((self._dc, data[0]))

    def _write_bulk(self, data):
        self.bulk_writes += 1
        self.sent.extend((self._dc, byte) for byte in bytes(data))

    def _module_exit(self):
        self.power_cut = True

    def take(self) -> list[tuple[int, int]]:
        sent, self.sent = self.sent, []
        self.bulk_writes = self.single_data_writes = 0
        return sent


@pytest.fixture
def wire(monkeypatch):
    """Load the vendored driver against the recorder instead of real GPIO/SPI."""
    wire = Wire()
    monkeypatch.setitem(sys.modules, EPDCONFIG, wire.as_module())
    sys.modules.pop(EPD_MODULE, None)
    yield wire
    sys.modules.pop(EPD_MODULE, None)  # Do not leave a driver bound to the recorder behind


@pytest.fixture
def driver(wire):
    from src.drivers.waveshare import WaveshareEPDDriver

    return WaveshareEPDDriver("epd7in5_V2", use_grayscale=True)


def _frames() -> dict[str, Image.Image]:
    size = (800, 480)
    pixels = size[0] * size[1]
    # The exact gray levels and the values next to them, where the vendor code special-cases
    edges = bytes([0x00, 0x3F, 0x40, 0x7F, 0x80, 0x81, 0xBF, 0xC0, 0xC1, 0xFF])
    return {
        "random": Image.frombytes("L", size, os.urandom(pixels)),
        "edges": Image.frombytes("L", size, edges * (pixels // len(edges))),
        "white": Image.new("L", size, 255),
    }


@pytest.mark.parametrize("name", ["random", "edges", "white"])
def test_fast_gray_path_sends_the_same_bytes_as_the_vendor_routines(driver, wire, name):
    image = _frames()[name]

    driver.epd.display_4Gray(driver.epd.getbuffer_4Gray(image.copy()))
    vendor = wire.take()

    driver.display(image.copy())
    fast_writes = (wire.bulk_writes, wire.single_data_writes)
    fast = wire.take()

    assert fast == vendor
    assert len([byte for dc, byte in fast if dc == 1]) == 96000
    assert fast_writes == (2, 0)  # One bulk write per plane, nothing byte by byte


def test_gray_frame_of_another_size_uses_the_vendor_routines(driver, wire):
    """The vendor code rotates a portrait frame; the fast path only takes the native size."""
    portrait = Image.new("L", (480, 800), 255)

    driver.display(portrait)

    assert wire.bulk_writes == 0
    assert wire.single_data_writes == 96000


def test_read_busy_returns_once_the_panel_is_ready(driver, wire):
    module = importlib.import_module(EPD_MODULE)
    polls = iter([0, 0, 1])
    module.epdconfig.digital_read = lambda pin: next(polls)

    driver.epd.ReadBusy()

    assert next(polls, None) is None  # Polled until the pin went high, no further


def test_read_busy_times_out_when_the_panel_never_answers(driver, wire, monkeypatch):
    module = importlib.import_module(EPD_MODULE)
    monkeypatch.setattr(module, "BUSY_TIMEOUT_S", 0.05)
    wire.busy_level = 0

    with pytest.raises(TimeoutError, match="still busy"):
        driver.epd.ReadBusy()


def test_sleep_cuts_power_when_the_panel_does_not_answer(driver, wire, monkeypatch):
    module = importlib.import_module(EPD_MODULE)
    monkeypatch.setattr(module, "BUSY_TIMEOUT_S", 0.05)
    wire.busy_level = 0

    with pytest.raises(TimeoutError):
        driver.sleep()

    assert wire.power_cut


def test_unreadable_busy_pin_raises_instead_of_reporting_busy(monkeypatch):
    """A BUSY pin that cannot be set up used to read as 0, which this panel takes as busy."""

    class Pin:
        def __init__(self, *args, **kwargs):
            pass

    def broken_button(*args, **kwargs):
        raise RuntimeError("GPIO busy")

    fakes = {
        "gpiozero": types.SimpleNamespace(
            LED=Pin, Button=broken_button, Device=types.SimpleNamespace(pin_factory=None)
        ),
        "gpiozero.pins": types.SimpleNamespace(),
        "gpiozero.pins.lgpio": types.SimpleNamespace(LGPIOFactory=Pin),
        "spidev": types.SimpleNamespace(SpiDev=Pin),
    }
    for name, module in fakes.items():
        monkeypatch.setitem(sys.modules, name, module)

    # epdconfig picks its board by reading /proc/cpuinfo when it is imported
    cpuinfo = types.SimpleNamespace(communicate=lambda: ("Model : Raspberry Pi 3", None))
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: cpuinfo)
    monkeypatch.delitem(sys.modules, EPDCONFIG, raising=False)
    try:
        epdconfig = importlib.import_module(EPDCONFIG)
        with pytest.raises(RuntimeError, match="GPIO busy"):
            epdconfig.digital_read(epdconfig.BUSY_PIN)
    finally:
        sys.modules.pop(EPDCONFIG, None)
