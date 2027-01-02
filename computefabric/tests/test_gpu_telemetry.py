import importlib.util
import unittest
from pathlib import Path
from unittest import mock

SRC = Path(__file__).resolve().parents[1] / "ComputeAgent" / "src" / "cust_func" / "get_specs.py"
spec = importlib.util.spec_from_file_location("cf_get_specs_test", SRC)
get_specs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(get_specs)


class GpuTelemetryTest(unittest.TestCase):
    def test_rocm_parse_card_and_bytes(self):
        text = "\n".join([
            "device,Card Series,VRAM Total Memory (B),VRAM Total Used Memory (B)",
            f"card0,AMD Instinct MI250,{65536 * 1024 * 1024},{1024 * 1024 * 1024}",
        ])
        gpus = get_specs._parse_rocm_csv(text)
        self.assertEqual(len(gpus), 1)
        self.assertEqual(gpus[0]["vendor"], "AMD")
        self.assertEqual(gpus[0]["memoryTotalMB"], 65536)
        self.assertEqual(gpus[0]["memoryFreeMB"], 64512)

    def test_rocm_parse_numeric_mb(self):
        text = "\n".join([
            "device,Card Series,VRAM Total Memory (MB),VRAM Total Used Memory (MB)",
            "0,Radeon RX 7900 XTX,24576,2048",
        ])
        gpus = get_specs._parse_rocm_csv(text)
        self.assertEqual(gpus[0]["memoryTotalMB"], 24576)
        self.assertEqual(gpus[0]["memoryFreeMB"], 22528)

    def test_apple_parse(self):
        data = {"SPDisplaysDataType": [{"sppci_model": "Apple M2", "spdisplays_vram_shared": "16 GB"}]}
        gpus = get_specs._parse_apple_profiler(data)
        self.assertEqual(gpus[0]["vendor"], "Apple")
        self.assertEqual(gpus[0]["memoryTotalMB"], 16384)

    def test_combined_and_fallback(self):
        with mock.patch.object(
            get_specs, "_detect_nvidia_gpus", return_value=[{"name": "RTX", "memoryTotalMB": 8192, "memoryFreeMB": 4096}]
        ), mock.patch.object(get_specs, "_detect_rocm_gpus", return_value=[]), mock.patch.object(
            get_specs, "_detect_apple_gpus", return_value=[]
        ):
            gpus = get_specs._detect_gpus()
        self.assertEqual(gpus[0]["vendor"], "NVIDIA")
        with mock.patch.object(get_specs.shutil, "which", return_value=None):
            self.assertEqual(get_specs._detect_rocm_gpus(), [])


if __name__ == "__main__":
    unittest.main()
