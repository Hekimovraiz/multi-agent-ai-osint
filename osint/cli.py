"""Komanda sətri interfeysi.

  python -m osint research "mövzu" [--mode quick|standard|deep] [--workers N] [--sensitive] [--lang az]
  python -m osint providers          aktiv provayderlər və açarların vəziyyəti
  python -m osint check              hər modelə qısa sınaq sorğusu (adlar/limitlər düzdürmü)
  python -m osint models <provider>  provayderin real model siyahısı
  python -m osint runs               əvvəlki araşdırmalar
  python -m osint report <run_id>    hesabatı yenidən yarat
  python -m osint demo               internetsiz/açarsız sınaq (saxta provayder və alətlərlə)
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time
from typing import Any

from .config import Settings, load_env, load_yaml
from .kb.store import KnowledgeBase
from .providers.base import ChatRequest
from .providers.registry import build_providers, parse_providers

COLORS = {"reset": "\033[0m", "dim": "\033[2m", "green": "\033[32m", "yellow": "\033[33m", "red": "\033[31m", "cyan": "\033[36m", "bold": "\033[1m"}


def c(text: str, color: str) -> str:
    if not sys.stdout.isatty():
        return text
    return f"{COLORS[color]}{text}{COLORS['reset']}"


def console_printer(verbose: bool = False):
    t0 = time.monotonic()

    def show(actor: str, kind: str, detail: Any) -> None:
        ts = c(f"[{time.monotonic() - t0:6.1f}s]", "dim")
        d = detail if isinstance(detail, dict) else {}
        if kind == "result" and actor == "gate":
            print(f"{ts} {c('QAPI', 'cyan')} tip={d.get('target_kind')} icazə={d.get('allowed')} dillər={d.get('languages')}")
        elif kind == "rooms":
            print(f"{ts} {c('PLAN', 'cyan')} {len(detail)} otaq:")
            for r in detail:
                print(f"         • {r}")
        elif kind == "workers":
            print(f"{ts} {c('KOMANDA', 'cyan')} {detail} paralel agent")
        elif kind == "assign":
            print(f"{ts} {c('→', 'cyan')} agent#{d['task']} [{d['room']}] {d['objective'][:90]}")
        elif kind == "tool":
            args = ", ".join(f"{k}={str(v)[:60]}" for k, v in d.get("args", {}).items())
            mark = c("✓", "green") if d.get("ok") else c("✗", "red")
            print(f"{ts}   {mark} {actor} {d.get('tool')}({args}) {c(d.get('model', ''), 'dim')}")
        elif kind == "finished":
            col = "green" if d.get("status") == "done" else "yellow"
            print(f"{ts} {c('■', col)} {actor} [{d.get('room')}] yeni={d.get('new')} təsdiq={d.get('confirm')} "
                  f"rədd={d.get('rejected')} iz={d.get('leads')} {c(','.join(d.get('models', [])), 'dim')}")
        elif kind == "fallback":
            print(f"{ts}   {c('↻ fallback', 'yellow')} {d.get('model')} soyuyur {d.get('cooldown')}s: {str(d.get('error'))[:90]}")
        elif kind == "disabled":
            print(f"{ts}   {c('⊘ söndürüldü', 'red')} {d.get('model')}: {str(d.get('error'))[:100]}")
        elif kind == "triage":
            print(f"{ts} {c('KOORDİNATOR', 'cyan')} təklif olunan iz: {d.get('proposed')}, qəbul: {d.get('accepted')}")
        elif kind == "room_saturated":
            print(f"{ts} {c('doydu', 'dim')} otaq: {detail}")
        elif kind == "phase":
            print(f"{ts} {c('MƏRHƏLƏ', 'bold')} {detail}")
        elif kind == "done" and actor == "verifier":
            print(f"{ts} {c('YOXLAMA', 'cyan')} {detail}")
        elif kind == "budget_exhausted":
            print(f"{ts} {c('BÜDCƏ BİTDİ', 'yellow')} {detail}")
        elif verbose:
            print(f"{ts} {c(actor, 'dim')} {kind} {str(detail)[:150]}")

    return show


def _providers(include_disabled: bool = False, only_with_keys: bool = True):
    specs = parse_providers(load_yaml("providers.yaml"))
    if include_disabled:
        for s in specs:
            s.enabled = True
    return specs, build_providers(specs, only_with_keys=only_with_keys)


# ----------------------------------------------------------------- commands
def cmd_research(args) -> int:
    settings = Settings.load(args.mode)
    if args.workers:
        settings.max_workers = args.workers
    if args.lang:
        settings.report_language = args.lang
    _, providers = _providers()
    if not providers:
        print(c("Heç bir provayder aktiv deyil. .env.example faylını .env adı ilə kopyalayıb ən azı bir API açarı yazın.", "red"))
        return 2
    print(c(f"Aktiv provayderlər: {', '.join(providers)}  |  rejim: {settings.mode}", "bold"))
    return asyncio.run(_run_research(settings, providers, args.topic, args.sensitive, args.verbose))


async def _run_research(settings, providers, topic, sensitive, verbose, toolbox_factory=None) -> int:
    from .orchestrator import Orchestrator

    kb = KnowledgeBase(settings.db_path)
    orch = Orchestrator(settings, providers, kb, sensitive=sensitive, on_event=console_printer(verbose), toolbox_factory=toolbox_factory)
    result = await orch.research(topic)
    if result.status != "done":
        print(c(f"\n{result.status.upper()}: {result.message}", "red"))
        return 1
    st = result.stats
    print()
    print(c("═" * 70, "green"))
    print(c(f" HAZIRDIR  run #{result.run_id}", "bold"))
    print(f" Faktlar: {st['facts']}   Tapşırıqlar: {st['tasks']}   Büdcə: {st['budget']}")
    print(f" Hesabat: {result.report_path}")
    print(f" JSON:    {result.report_path.with_suffix('.json')}")
    print(c("═" * 70, "green"))
    used = [r for r in st["router"] if r["calls"]]
    if used:
        print("\n Model istifadəsi:")
        for r in sorted(used, key=lambda x: -x["calls"]):
            flag = f" ⊘ {r['disabled'][:50]}" if r["disabled"] else ""
            print(f"   {r['model']:<55} sorğu={r['calls']:<4} xəta={r['errors']:<3} ~{r['avg_latency']}s{flag}")
    return 0


def cmd_sync(args) -> int:
    from .sync import sync

    asyncio.run(sync(args.provider, args.max_test, args.per_tier))
    return 0


def cmd_providers(args) -> int:
    specs, active = _providers(only_with_keys=False)
    print(f"{'PROVAYDER':<14}{'VƏZİYYƏT':<26}{'MODEL':<8}AÇAR DƏYİŞƏNİ")
    for s in specs:
        if not s.enabled:
            state = c("söndürülüb (yaml)", "dim")
        elif s.has_credentials:
            state = c("AKTİV", "green")
        else:
            state = c("açar yoxdur", "yellow")
        print(f"{s.id:<14}{state:<35}{len(s.models):<8}{s.api_key_env or '-'}")
    n = sum(1 for s in specs if s.enabled and s.has_credentials)
    print(f"\nAktiv: {n} provayder, {sum(len(s.models) for s in specs if s.enabled and s.has_credentials)} model")
    return 0


def cmd_check(args) -> int:
    _, providers = _providers()
    if not providers:
        print(c("Aktiv provayder yoxdur.", "red"))
        return 2

    async def run():
        async def one(p, m):
            t0 = time.monotonic()
            try:
                r = await p.chat(m, ChatRequest(messages=[{"role": "user", "content": "Reply with one word: OK"}], max_tokens=300))
                return m.id, True, f"{time.monotonic() - t0:.1f}s  {r.text.strip()[:40]!r}"
            except Exception as e:
                return m.id, False, f"{type(e).__name__}: {str(e)[:110]}"

        jobs = [one(p, m) for p in providers.values() for m in p.spec.models if not args.provider or p.spec.id == args.provider]
        for mid, ok, info in await asyncio.gather(*jobs):
            print(f"{c('OK ', 'green') if ok else c('XƏTA', 'red')} {mid:<55} {info}")

    asyncio.run(run())
    return 0


def cmd_models(args) -> int:
    _, providers = _providers()
    p = providers.get(args.provider)
    if not p:
        print(c(f"'{args.provider}' aktiv deyil (açar yoxdur və ya ad səhvdir).", "red"))
        return 2
    for name in asyncio.run(p.list_models()):
        print(name)
    return 0


def cmd_runs(args) -> int:
    kb = KnowledgeBase(Settings.load().db_path)
    for r in kb.list_runs(30):
        print(f"#{r['id']:<4} {r['status']:<9} {time.strftime('%Y-%m-%d %H:%M', time.localtime(r['created']))}  {r['topic'][:70]}")
    return 0


def cmd_report(args) -> int:
    from .orchestrator import Orchestrator

    settings = Settings.load()
    _, providers = _providers()
    kb = KnowledgeBase(settings.db_path)
    orch = Orchestrator(settings, providers, kb)
    path = asyncio.run(orch.regenerate_report(args.run_id))
    print(f"Hesabat: {path}")
    return 0


def cmd_web(args) -> int:
    from .web import serve

    serve(args.port, not args.no_browser, args.host)
    return 0


def cmd_demo(args) -> int:
    from .demo import run_demo

    return asyncio.run(run_demo())


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # Windows konsolunda Azərbaycan hərfləri üçün
        except Exception:
            pass
    if sys.platform == "win32":
        os.system("")  # Windows terminalında rəngləri aktivləşdirir
    load_env()
    ap = argparse.ArgumentParser(prog="osint", description="OSINT Multi-Agent Research System")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("research", help="mövzunu araşdır")
    r.add_argument("topic")
    r.add_argument("--mode", choices=["quick", "standard", "deep"])
    r.add_argument("--workers", type=int)
    r.add_argument("--lang", help="hesabat dili (az, en, ...)")
    r.add_argument("--sensitive", action="store_true", help="yalnız datanı öyrənmə üçün saxlamayan provayderlər")
    r.add_argument("-v", "--verbose", action="store_true")
    r.set_defaults(fn=cmd_research)

    sub.add_parser("providers", help="provayderlərin vəziyyəti").set_defaults(fn=cmd_providers)
    sy = sub.add_parser("sync", help="provayderlərdən işlək modelləri tap və saxla")
    sy.add_argument("provider", nargs="?")
    sy.add_argument("--max-test", type=int, default=15)
    sy.add_argument("--per-tier", type=int, default=2)
    sy.set_defaults(fn=cmd_sync)
    ch = sub.add_parser("check", help="modelləri sına")
    ch.add_argument("provider", nargs="?")
    ch.set_defaults(fn=cmd_check)
    m = sub.add_parser("models", help="provayderin model siyahısı")
    m.add_argument("provider")
    m.set_defaults(fn=cmd_models)
    sub.add_parser("runs", help="əvvəlki araşdırmalar").set_defaults(fn=cmd_runs)
    rp = sub.add_parser("report", help="hesabatı yenidən yarat")
    rp.add_argument("run_id", type=int)
    rp.set_defaults(fn=cmd_report)
    sub.add_parser("demo", help="internetsiz sınaq").set_defaults(fn=cmd_demo)
    w = sub.add_parser("web", help="veb-interfeysi aç")
    w.add_argument("--port", type=int, default=int(os.environ.get("PORT") or 8765), help="default: $PORT or 8765")
    w.add_argument("--host", default=os.environ.get("OSINT_HOST") or "127.0.0.1",
                   help="127.0.0.1 (local, default) or 0.0.0.0 for hosting; hosting requires OSINT_PASSWORD")
    w.add_argument("--no-browser", action="store_true")
    w.set_defaults(fn=cmd_web)

    args = ap.parse_args(argv)
    try:
        return int(args.fn(args) or 0)
    except KeyboardInterrupt:
        print(c("\nDayandırıldı. Toplanan faktlar bazada qalır: `python -m osint runs` və `python -m osint report <id>`.", "yellow"))
        return 130
