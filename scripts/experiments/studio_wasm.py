"""No WASI, host calls or shared seat state. Loaded only inside the game subprocess."""

import hashlib
import json
from dataclasses import asdict
from functools import lru_cache
from pathlib import Path

import wasmtime as wasm

from scripts.experiments.studio_plugin import validate


@lru_cache(maxsize=4)
def compile_module(path, expected):
    source = Path(path).read_bytes()
    if len(source) > 131072 or not source.startswith(b"\0asm") or hashlib.sha256(source).hexdigest() != expected:
        raise ValueError("Invalid module revision")
    config = wasm.Config()
    config.consume_fuel = True
    config.wasm_threads = False
    config.wasm_memory64 = False
    config.wasm_multi_memory = False
    config.cranelift_opt_level = "none"
    engine = wasm.Engine(config)
    module = wasm.Module(engine, source)
    if module.imports:
        raise ValueError("No imports permitted")
    return engine, module


class WasmPlanner:
    def __init__(self, path, digest):
        engine, module = compile_module(path, digest)
        store = wasm.Store(engine)
        store.set_limits(memory_size=4 * 1024 * 1024, table_elements=1024, instances=1, tables=1, memories=1)
        store.set_fuel(1000000)
        exports = wasm.Instance(store, module, []).exports(store)
        self.store = store
        self.memory = exports["memory"]
        self.decide = exports["decide"]
        if not isinstance(self.memory, wasm.Memory) or not isinstance(self.decide, wasm.Func):
            raise ValueError
        sig = self.decide.type(store)
        if list(map(str, sig.params)) != ["i32", "i32"] or list(map(str, sig.results)) != ["i32"]:
            raise ValueError
        self.failed = False

    def next_step(self, request, context):
        from backend.agent_harness import ActionSelection
        from backend.agent_harness import HarnessStep

        try:
            options = request.action_space.options
            payload = json.dumps(
                {"view": request.information_state.observation, "options": [asdict(o) for o in options]},
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode()
            if len(payload) > 256 * 1024:
                raise ValueError
            self.store.set_fuel(2000000)
            self.memory.write(self.store, payload, 8192)
            index = self.decide(self.store, len(payload), len(options))
            if not 0 <= index < len(options):
                raise ValueError
            option = options[index]
            response = {}
            if option.action_type == "talk":
                text = bytes(self.memory.read(self.store, 0, 8192)).split(b"\0", 1)[0].decode()
                response = {"speech": text}
            choice, response = validate({"option_id": option.option_id, "response": response}, options)
            return HarnessStep.select_action(ActionSelection(choice, response, metadata={"simulated": True}))
        except Exception:
            self.failed = True
            raise
