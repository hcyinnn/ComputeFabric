import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

# Stub optional deps so the module imports anywhere.
for name in ("cpuinfo", "psutil"):
    sys.modules.setdefault(name, types.ModuleType(name))

SRC = Path(__file__).resolve().parents[1] / "ComputeAgent" / "src" / "cust_func" / "get_specs.py"
spec = importlib.util.spec_from_file_location("get_specs", SRC)
get_specs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(get_specs)


class GpuTelemetryTest(unittest.TestCase):
    def test_rocm_parse(self):
        text = chr(10).join([
            "device,Card Series,VRAM Total Memory (MB),VRAM Total Used Memory (MB)",
            "0,AMD Instinct MI250,65536,1024",
        ])
        gpus = get_specs._parse_rocm_csv(text)
        self.assertEqual(gpus[0]["vendor"], "AMD")
        self.assertEqual(gpus[0]["memoryTotalMB"], 65536)
        self.assertEqual(gpus[0]["memoryFreeMB"], 64512)

    def test_apple_parse(self):
        data = {"SPDisplaysDataType": [{"sppci_model": "Apple M2", "spdisplays_vram_shared": "16 GB"}]}
        gpus = get_specs._parse_apple_profiler(data)
        self.assertEqual(gpus[0]["vendor"], "Apple")
        self.assertEqual(gpus[0]["memoryTotalMB"], 16384)

    def test_combined_and_fallback(self):
        with mock.patch.object(get_specs, "_detect_nvidia_gpus", return_value=[{"name": "RTX", "memoryTotalMB": 8192, "memoryFreeMB": 4096}]), mock.patch.object(get_specs, "_detect_rocm_gpus", return_value=[]), mock.patch.object(get_specs, "_detect_apple_gpus", return_value=[]):
            gpus = get_specs._detect_gpus()
        self.assertEqual(gpus[0]["vendor"], "NVIDIA")
        with mock.patch.object(get_specs.shutil, "which", return_value=None):
            self.assertEqual(get_specs._detect_rocm_gpus(), [])


if __name__ == "__main__":
    unittest.main()
