"""Runs the seed steps in dependency order. Each phase adds its step here."""
from __future__ import annotations

import importlib
import random
import time

from app.seed import db as seeddb
from app.seed import reference, world

# (module, function) executed in order with (session, rng, ctx, scale). Missing modules are skipped (phased delivery).
OPTIONAL_STEPS = [
    ("app.seed.accounts", "seed_accounts"),
    ("app.seed.payments_seed", "seed_payments"),
    ("app.seed.history", "seed_history"),
    ("app.seed.ops_seed", "seed_ops"),
    ("app.seed.content_seed", "seed_content"),
    ("app.seed.comms_seed", "seed_comms"),
    ("app.seed.ai_seed", "seed_ai"),
    ("app.seed.cash_seed", "seed_cash"),
    ("app.seed.demo_topup", "seed_demo_topup"),
]


def run(eng, rng: random.Random, scale: float) -> None:  # noqa: ANN001
    ctx: dict = {"scale": scale}
    with seeddb.session(eng) as s:
        t = time.time()
        ctx["ref"] = reference.seed_reference_sync(s, rng) if hasattr(reference, "seed_reference_sync") else _ref_sync(s, rng)
        ctx["W"] = world.seed_world(s, rng, ctx["ref"])
        s.commit()
        print(f"  reference + world: {time.time() - t:.1f}s")
    for mod, fn in OPTIONAL_STEPS:
        try:
            m = importlib.import_module(mod)
        except ModuleNotFoundError as e:
            if e.name and mod.startswith(e.name):
                continue
            raise
        t = time.time()
        with seeddb.session(eng) as s:
            getattr(m, fn)(s, rng, ctx)
            s.commit()
        print(f"  {fn}: {time.time() - t:.1f}s")


def _ref_sync(s, rng):  # noqa: ANN001
    """reference.seed_reference is written against AsyncSession's awaitable API; run it on the sync session with a shim."""
    import asyncio

    class _Shim:
        def __init__(self, sess):  # noqa: ANN001
            self._s = sess

        def add(self, o):  # noqa: ANN001
            self._s.add(o)

        async def execute(self, *a, **k):  # noqa: ANN002, ANN003
            return self._s.execute(*a, **k)

        async def flush(self):
            self._s.flush()

    return asyncio.run(reference.seed_reference(_Shim(s), rng))
