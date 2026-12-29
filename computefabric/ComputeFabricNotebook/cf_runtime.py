import base64
import concurrent.futures
import hashlib
import hmac
import inspect
import json
import math
import os
import sys
import textwrap
import time
import uuid

import cloudpickle
import requests


def _encode_json_safe(val):
    """Encode common Python return values without pickle; raise TypeError if unsupported."""
    if val is None or isinstance(val, (bool, int, str)):
        return val
    if isinstance(val, float):
        if math.isnan(val):
            return {"__cf_type__": "float", "value": "nan"}
        if math.isinf(val):
            return {"__cf_type__": "float", "value": "inf" if val > 0 else "-inf"}
        return val
    if isinstance(val, tuple):
        return {"__cf_type__": "tuple", "items": [_encode_json_safe(x) for x in val]}
    if isinstance(val, set):
        return {"__cf_type__": "set", "items": [_encode_json_safe(x) for x in val]}
    if isinstance(val, list):
        return [_encode_json_safe(x) for x in val]
    if isinstance(val, dict):
        out = {}
        for k, v in val.items():
            if not isinstance(k, str):
                raise TypeError("Non-string dict key")
            out[k] = _encode_json_safe(v)
        return out
    # Version-independent NumPy ndarray envelope (avoids NumPy 2.x <-> 1.26.x pickle incompatibilities)
    try:
        import numpy as np

        if isinstance(val, np.ndarray) and val.dtype != object and val.nbytes <= 16 * 1024 * 1024:
            return {
                "__cf_type__": "ndarray_bytes",
                "dtype": str(val.dtype),
                "shape": list(val.shape),
                "b64": base64.b64encode(np.ascontiguousarray(val).tobytes()).decode("ascii"),
            }
        if isinstance(val, np.generic):
            return _encode_json_safe(val.item())
    except Exception:
        pass
    raise TypeError(f"Unsupported JSON-safe type: {type(val).__name__}")


def _decode_json_safe(val):
    if isinstance(val, dict):
        cf_type = val.get("__cf_type__")
        if cf_type == "float":
            v = val.get("value")
            if v == "nan":
                return float("nan")
            if v == "inf":
                return float("inf")
            if v == "-inf":
                return float("-inf")
        if cf_type == "ndarray_bytes":
            import numpy as np

            raw = base64.b64decode(val["b64"].encode("ascii"))
            return np.frombuffer(raw, dtype=np.dtype(val["dtype"])).reshape(val["shape"]).copy()
        if cf_type == "tuple":
            return tuple(_decode_json_safe(x) for x in val.get("items", []))
        if cf_type == "set":
            return {_decode_json_safe(x) for x in val.get("items", [])}
        return {k: _decode_json_safe(v) for k, v in val.items()}
    if isinstance(val, list):
        return [_decode_json_safe(x) for x in val]
    return val


def _extract_callable_source(fn):
    try:
        src = textwrap.dedent(inspect.getsource(fn))
        return src, getattr(fn, "__name__", None)
    except Exception:
        return None, getattr(fn, "__name__", None)


class RemoteFuture:
    """Represents an asynchronous task running on a ComputeAgent worker container."""

    def __init__(self, future, task_id: str, target: str):
        self._future = future
        self.task_id = task_id
        self.target = target

    def result(self, timeout=None):
        return self._future.result(timeout=timeout)

    def done(self) -> bool:
        return self._future.done()


class ExperimentRun:
    """Context manager for tracking parameters, metrics, and artifacts in ComputeFabric."""

    def __init__(self, runtime, run_data: dict):
        self._runtime = runtime
        self.data = run_data or {}
        self.run_id = self.data.get("id", "")
        self.experiment_id = self.data.get("experimentId", "")
        self.experiment_name = self.data.get("experimentName", "default")
        self.name = self.data.get("name", self.run_id)

    def log_params(self, params: dict):
        return self._runtime.log_params(params, run_id=self.run_id)

    def log_metric(self, key: str, value: float, step: int = 0):
        return self._runtime.log_metric(key, value, step=step, run_id=self.run_id)

    def log_metrics(self, metrics: dict, step: int = 0):
        return self._runtime.log_metrics(metrics, step=step, run_id=self.run_id)

    def end(self, status: str = "finished"):
        return self._runtime.end_run(status=status, run_id=self.run_id)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.end(status="failed" if exc_type is not None else "finished")
        return False


class ComputeFabricRuntime:
    """Cluster-aware distributed execution helpers exposed as `cf` inside notebook cells."""

    def __init__(self, comm_server_url: str, cluster_token: str = ""):
        self.comm_server_url = comm_server_url.rstrip("/")
        self.cluster_token = cluster_token
        self._executor = concurrent.futures.ThreadPoolExecutor(max_workers=32)
        self._active_run_id = None

    def _headers(self):
        return {"X-CF-Token": self.cluster_token} if self.cluster_token else {}

    def cluster_info(self):
        """Return currently connected worker containers and their capacity."""
        resp = requests.get(
            f"{self.comm_server_url}/available",
            headers=self._headers(),
            timeout=5,
        )
        resp.raise_for_status()
        agents = resp.json().get("agents", [])
        summary = []
        for a in agents:
            specs = a.get("specs") or {}
            cpu = specs.get("CPU") or {}
            ram = specs.get("RAM") or {}
            gpus = specs.get("GPU") or []
            summary.append(
                {
                    "nodeId": a.get("nodeId"),
                    "nodeName": a.get("nodeName") or a.get("nodeId"),
                    "origin": a.get("origin", "lan"),
                    "ip": a.get("ip"),
                    "status": a.get("status", "idle"),
                    "activeTasks": a.get("activeTasks", 0),
                    "maxConcurrent": a.get("maxConcurrent", 1),
                    "cores": cpu.get("physicalCores") or cpu.get("cores") or 1,
                    "cpuLoadPercent": cpu.get("loadPercent"),
                    "ramFreeGB": round((ram.get("free") or 0) / (1024 ** 3), 2),
                    "ramTotalGB": round((ram.get("total") or 0) / (1024 ** 3), 2),
                    "gpuCount": len(gpus),
                    "gpus": gpus,
                }
            )
        return summary

    def _decode_remote_result(self, data: dict, field_json: str = "result_json", field_b64: str = "result_b64"):
        if field_json in data and data[field_json] is not None:
            return _decode_json_safe(data[field_json])
        if data.get(field_b64):
            allow_pickle = os.getenv("CF_ALLOW_UNSAFE_PICKLE", "false").strip().lower() == "true"
            if not allow_pickle:
                raise RuntimeError(
                    "Refusing unsafe cloudpickle result deserialization from worker "
                    "(return JSON/tuple/dict types or set CF_ALLOW_UNSAFE_PICKLE=true)"
                )
            sig = data.get("result_sig") or ""
            if self.cluster_token:
                if not sig:
                    raise RuntimeError("Missing HMAC signature on remote pickle result")
                expected = hmac.new(
                    self.cluster_token.encode("utf-8"),
                    data[field_b64].encode("ascii"),
                    hashlib.sha256,
                ).hexdigest()
                if not hmac.compare_digest(sig, expected):
                    raise RuntimeError("Invalid HMAC signature on remote pickle result")
            return cloudpickle.loads(base64.b64decode(data[field_b64].encode("ascii")))
        return None

    def _execute_callable(self, fn, args, kwargs, target="auto", timeout=300, require_gpu=False, task_id=None):
        task_id = task_id or f"cf-submit-{uuid.uuid4().hex[:10]}"
        effective_target = "auto-gpu" if (require_gpu and target == "auto") else target
        fn_source, fn_name = _extract_callable_source(fn)
        payload = {
            "mode": "callable",
            "py_version": f"{sys.version_info.major}.{sys.version_info.minor}",
            "fn_source": fn_source,
            "fn_name": fn_name,
            "fn_b64": base64.b64encode(cloudpickle.dumps(fn)).decode("ascii"),
            "args_b64": base64.b64encode(cloudpickle.dumps(args)).decode("ascii"),
            "kwargs_b64": base64.b64encode(cloudpickle.dumps(kwargs)).decode("ascii"),
        }
        resp = requests.post(
            f"{self.comm_server_url}/execute",
            headers=self._headers(),
            json={
                "type": "execute",
                "nodeId": effective_target,
                "taskId": task_id,
                "payload": payload,
                "timeoutMs": int(timeout * 1000),
                "requireGpu": bool(require_gpu),
            },
            timeout=timeout + 10,
        )
        if resp.status_code == 503:
            if require_gpu:
                raise RuntimeError("No GPU worker nodes connected to execute cf.submit(require_gpu=True)")
            print("[cf] No worker containers connected; executing locally.", flush=True)
            return fn(*args, **kwargs)
        resp.raise_for_status()
        data = resp.json()
        if data.get("output"):
            print(data["output"], end="" if data["output"].endswith("\n") else "\n", flush=True)
        if data.get("error"):
            raise RuntimeError(f"Remote execution error on {data.get('nodeName')}: {data['error']}")
        return self._decode_remote_result(data)

    def submit(self, fn, *args, target="auto", timeout=300, require_gpu=False, **kwargs) -> RemoteFuture:
        """Asynchronously submit a Python callable to an auto-selected or named worker."""
        task_id = f"cf-future-{uuid.uuid4().hex[:10]}"
        fut = self._executor.submit(self._execute_callable, fn, args, kwargs, target, timeout, require_gpu, task_id)
        return RemoteFuture(fut, task_id=task_id, target=target)

    def gather(self, futures, timeout=None):
        """Wait for a list of RemoteFutures and return their results in order."""
        if timeout is None:
            return [f.result() for f in futures]
        deadline = time.monotonic() + float(timeout)
        results = []
        for f in futures:
            remaining = max(0.0, deadline - time.monotonic())
            results.append(f.result(timeout=remaining))
        return results

    def map(
        self,
        fn,
        items,
        chunk_size=None,
        timeout=300,
        fallback_local=True,
        require_gpu=False,
        checkpoint_id=None,
        resume=True,
        max_retries=2,
    ):
        """Distribute `fn(item)` across all connected worker containers in parallel.

        Pass `checkpoint_id="my-sweep"` to persist shard progress in SQLite so interrupted
        or preempted batches resume automatically without re-running finished shards.
        """
        item_list = list(items)
        if not item_list:
            return []

        try:
            workers = self.cluster_info()
        except Exception:
            workers = []

        workers = [w for w in workers if not require_gpu or w.get("gpuCount", 0) > 0]
        if not workers and not checkpoint_id:
            if fallback_local and not require_gpu:
                print("[cf.map] No worker containers connected; executing locally.", flush=True)
                return [fn(x) for x in item_list]
            msg = "No GPU worker nodes connected to distribute cf.map(require_gpu=True)" if require_gpu else "No worker containers connected to distribute cf.map()"
            raise RuntimeError(msg)

        total_slots = max(1, sum(max(1, w.get("maxConcurrent", 1)) for w in workers)) if workers else 1
        if chunk_size is None:
            num_chunks = min(len(item_list), total_slots * 2)
            chunk_size = max(1, math.ceil(len(item_list) / num_chunks))

        chunks = [item_list[i : i + chunk_size] for i in range(0, len(item_list), chunk_size)]
        fn_b64 = base64.b64encode(cloudpickle.dumps(fn)).decode("ascii")
        fn_source, fn_name = _extract_callable_source(fn)
        py_version = f"{sys.version_info.major}.{sys.version_info.minor}"

        batch_id = str(checkpoint_id).strip() if checkpoint_id else f"batch-{uuid.uuid4().hex[:8]}"
        shared_payload = {
            "mode": "map_chunk",
            "py_version": py_version,
            "fn_source": fn_source,
            "fn_name": fn_name,
            "fn_b64": fn_b64,
        }
        batch_tasks = []
        for idx, chunk in enumerate(chunks):
            batch_tasks.append(
                {
                    "taskId": f"cf-map-{batch_id}-{idx}",
                    "type": "execute",
                    "requireGpu": bool(require_gpu),
                    "payload": {
                        "items_b64": base64.b64encode(cloudpickle.dumps(chunk)).decode("ascii"),
                    },
                }
            )

        waves = max(1, math.ceil(len(chunks) / total_slots))
        http_timeout = max(timeout + 30, timeout * waves + 30)
        try:
            resp = requests.post(
                f"{self.comm_server_url}/distribute/batch",
                headers=self._headers(),
                json={
                    "batchId": batch_id,
                    "checkpointId": str(checkpoint_id).strip() if checkpoint_id else None,
                    "resume": bool(resume and checkpoint_id),
                    "sharedPayload": shared_payload,
                    "tasks": batch_tasks,
                    "maxRetries": int(max_retries),
                    "timeoutMs": int(timeout * 1000),
                    "requireGpu": bool(require_gpu),
                },
                timeout=http_timeout,
            )
        except (requests.Timeout, KeyboardInterrupt):
            try:
                requests.post(
                    f"{self.comm_server_url}/interrupt",
                    headers=self._headers(),
                    json={"batchId": batch_id},
                    timeout=5,
                )
            except Exception:
                pass
            raise
        resp.raise_for_status()
        body = resp.json()
        results = body.get("results", [])
        resumed_count = int(body.get("resumedCount", 0) or 0)

        combined = []
        used_nodes = set()
        for r in results:
            if r.get("nodeName"):
                used_nodes.add(r["nodeName"])
            if r.get("output"):
                print(r["output"], end="" if r["output"].endswith("\n") else "\n", flush=True)
            if r.get("error"):
                raise RuntimeError(f"Distributed chunk {r.get('index')} failed: {r['error']}")
            chunk_res = self._decode_remote_result(r)
            combined.extend(chunk_res)

        resume_note = f" ({resumed_count}/{len(chunks)} shards resumed from checkpoint '{batch_id}')" if resumed_count else ""
        print(
            f"[cf.map] Completed {len(item_list)} item(s) across {len(used_nodes)} worker(s): {', '.join(sorted(used_nodes))}{resume_note}",
            flush=True,
        )
        return combined

    # ── Experiment Tracking API ──────────────────────────────────────────────

    def start_run(self, experiment: str = "default", name: str = None, params: dict = None, tags: dict = None) -> ExperimentRun:
        """Start a tracked experiment run (usable as a context manager)."""
        import urllib.parse

        exp_name = str(experiment or "default").strip() or "default"
        encoded = urllib.parse.quote(exp_name, safe="")
        resp = requests.post(
            f"{self.comm_server_url}/experiments/{encoded}/runs",
            headers=self._headers(),
            json={
                "experimentName": exp_name,
                "name": name,
                "params": params or {},
                "tags": tags or {},
                "nodeId": "head",
            },
            timeout=10,
        )
        resp.raise_for_status()
        run_data = resp.json().get("run") or {}
        self._active_run_id = run_data.get("id")
        return ExperimentRun(self, run_data)

    def log_params(self, params: dict, run_id: str = None):
        rid = run_id or self._active_run_id
        if not rid:
            raise RuntimeError("No active experiment run. Call cf.start_run() first or pass run_id=...")
        resp = requests.patch(
            f"{self.comm_server_url}/runs/{rid}",
            headers=self._headers(),
            json={"params": params or {}},
            timeout=10,
        )
        resp.raise_for_status()
        return resp.json().get("run")

    def log_metric(self, key: str, value: float, step: int = 0, run_id: str = None):
        rid = run_id or self._active_run_id
        if not rid:
            raise RuntimeError("No active experiment run. Call cf.start_run() first or pass run_id=...")
        resp = requests.post(
            f"{self.comm_server_url}/runs/{rid}/metrics",
            headers=self._headers(),
            json={"key": str(key), "value": float(value), "step": int(step)},
            timeout=10,
        )
        resp.raise_for_status()
        return resp.json()

    def log_metrics(self, metrics: dict, step: int = 0, run_id: str = None):
        rid = run_id or self._active_run_id
        if not rid:
            raise RuntimeError("No active experiment run. Call cf.start_run() first or pass run_id=...")
        batch = [{"key": str(k), "value": float(v), "step": int(step)} for k, v in (metrics or {}).items()]
        resp = requests.post(
            f"{self.comm_server_url}/runs/{rid}/metrics",
            headers=self._headers(),
            json={"metrics": batch},
            timeout=10,
        )
        resp.raise_for_status()
        return resp.json()

    def end_run(self, status: str = "finished", run_id: str = None):
        rid = run_id or self._active_run_id
        if not rid:
            return None
        resp = requests.patch(
            f"{self.comm_server_url}/runs/{rid}",
            headers=self._headers(),
            json={"status": str(status), "finishedAt": int(time.time() * 1000)},
            timeout=10,
        )
        resp.raise_for_status()
        if rid == self._active_run_id:
            self._active_run_id = None
        return resp.json().get("run")

    def list_experiments(self):
        resp = requests.get(f"{self.comm_server_url}/experiments", headers=self._headers(), timeout=10)
        resp.raise_for_status()
        return resp.json().get("experiments", [])

    def list_runs(self, experiment: str = None, limit: int = 100):
        params = {"limit": int(limit)}
        if experiment:
            params["experiment"] = str(experiment)
        resp = requests.get(f"{self.comm_server_url}/runs", headers=self._headers(), params=params, timeout=10)
        resp.raise_for_status()
        return resp.json().get("runs", [])

    def get_param(self, name: str, default=None):
        """Fetch a Systems Manager parameter (decrypts secrets transparently on Head)."""
        import urllib.parse

        key = str(name or "").strip()
        if not key:
            return default
        encoded = urllib.parse.quote(key, safe="")
        try:
            resp = requests.get(
                f"{self.comm_server_url}/ssm/params/{encoded}/value",
                headers=self._headers(),
                timeout=10,
            )
            if resp.status_code == 404:
                return default
            resp.raise_for_status()
            data = resp.json()
            if data.get("found"):
                return data.get("value")
            return default
        except Exception:
            return default
