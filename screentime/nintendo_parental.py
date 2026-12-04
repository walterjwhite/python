#!/usr/bin/env python3
"""Nintendo's side of the screen-time pool: a JSON-lines sidecar.

The daemon (active_programming_go, `screentime/`) owns the policy; this file
owns the private API, because pynintendoparental already tracks Nintendo's
login dance.

    nintendo_parental.py --token-file FILE --timezone America/New_York

reads one JSON request from stdin and writes one JSON response to stdout:

    {"op": "ping"}                              -> {"ok": true, "consoles": [...]}
    {"op": "usage"}                             -> {"ok": true, "usage": [
                                                     {"serial": "XKW...", "today_playtime_s": 1234}]}
    {"op": "limit", "limits": {"XKW...": 120},  -> {"ok": true}
     "forced": false}

`--login` instead mints a session token interactively, for
`agenix -e secrets/host/nintendo-session-token.age`.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys


class Modes:
    """The two enums the sidecar needs, resolved once so tests need no library."""

    def __init__(self, timer_mode, restriction_mode):
        self.timer_mode = timer_mode
        self.restriction_mode = restriction_mode


def today_seconds(device) -> int:
    """The console's own playtime today, in seconds.

    Nintendo counts whole minutes and the figure lags a sync, so it is a floor:
    the daemon keeps the largest value it has seen.
    """
    return int(float(getattr(device, "today_playing_time", 0) or 0) * 60)


async def apply_limit(device, minutes: int, forced: bool, modes: Modes) -> None:
    """Set today's limit on one console.

    EACH_DAY_OF_THE_WEEK first: in DAILY mode the same limit would be written
    over every day of the week, destroying the schedule the console already has
    for the others. update_max_daily_playtime then edits only today's entry.
    """
    await device.set_timer_mode(modes.timer_mode)
    await device.update_max_daily_playtime(minutes)
    if forced:
        await device.set_restriction_mode(modes.restriction_mode)


async def handle(api, request: dict, modes: Modes) -> dict:
    """Answer one request. Raises on anything the daemon must see in its log."""
    op = request.get("op")
    if op == "ping":
        return {"ok": True, "consoles": sorted(api.devices)}
    if op == "usage":
        return {
            "ok": True,
            "usage": [
                {"serial": serial, "today_playtime_s": today_seconds(device)}
                for serial, device in sorted(api.devices.items())
            ],
        }
    if op == "limit":
        limits = request.get("limits") or {}
        missing = [serial for serial in limits if serial not in api.devices]
        if missing:
            raise LookupError("console(s) not on this Nintendo account: " + ", ".join(missing))
        forced = bool(request.get("forced"))
        for serial, minutes in limits.items():
            await apply_limit(api.devices[serial], int(minutes), forced, modes)
        return {"ok": True}
    raise ValueError(f"unknown op {op!r}")


def real_modes() -> Modes:
    from pynintendoparental.enum import DeviceTimerMode, RestrictionMode

    return Modes(DeviceTimerMode.EACH_DAY_OF_THE_WEEK, RestrictionMode.FORCED_TERMINATION)


async def serve(token_file: str, timezone: str, lang: str, request: dict) -> dict:
    import aiohttp
    from pynintendoparental import Authenticator, NintendoParental

    with open(token_file, encoding="utf-8") as handle:
        token = handle.read().strip()
    async with aiohttp.ClientSession() as session:
        auth = Authenticator(session_token=token, client_session=session)
        await auth.async_complete_login(use_session_token=True)
        api = await NintendoParental.create(auth, timezone=timezone, lang=lang)
        return await handle(api, request, real_modes())


async def login(timezone: str, lang: str) -> int:
    """Mint a session token: the one manual step Nintendo makes unavoidable."""
    import aiohttp
    from pynintendoparental import Authenticator, NintendoParental

    async with aiohttp.ClientSession() as session:
        auth = Authenticator(client_session=session)
        print(f"Open this URL and sign in:\n  {auth.login_url}", file=sys.stderr)
        await auth.async_complete_login(input("Paste the redirect URL here: ").strip())
        api = await NintendoParental.create(auth, timezone=timezone, lang=lang)
        print("\nConsoles on this account (serial -> name):", file=sys.stderr)
        for serial, device in sorted(api.devices.items()):
            print(f"  {serial}  {getattr(device, 'name', '?')}", file=sys.stderr)
        print("\nSession token (paste into agenix):", file=sys.stderr)
        print(getattr(auth, "session_token", ""))
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--token-file", help="file holding the Nintendo session token")
    parser.add_argument("--timezone", default="UTC", help="IANA timezone Nintendo's API should use")
    parser.add_argument("--lang", default="en-US")
    parser.add_argument("--login", action="store_true", help="mint a session token and print it")
    args = parser.parse_args(argv)

    if args.login:
        return asyncio.run(login(args.timezone, args.lang))
    if not args.token_file:
        parser.error("--token-file is required unless --login is given")

    try:
        request = json.loads(sys.stdin.readline() or "{}")
        response = asyncio.run(serve(args.token_file, args.timezone, args.lang, request))
    except Exception as err:  # the daemon logs this message and retries next tick
        response = {"ok": False, "error": f"{type(err).__name__}: {err}"}

    json.dump(response, sys.stdout)
    sys.stdout.write("\n")
    return 0 if response.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
