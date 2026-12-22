"""Zen Scanner on GitHub: runs the stock scan on weekdays (~11:30 Central), ZenFlow signals every
15 min while futures trade, the futures scan
every half hour on Asia-session evenings (Sun-Thu 5 PM to midnight Central) and the review on Saturdays,
then writes README.md / FUTURES.md / REVIEW.md and rebuilds the website (docs/)."""
import contextlib
import datetime as dt
import io
import os
import sys
from zoneinfo import ZoneInfo

import zen_scanner as z
import zen_futures as zf
import zen_site

z.LOG_FILE = "zen_log.csv"
z.SHOW_DETAILS = False
now = dt.datetime.now(ZoneInfo("America/Chicago"))
# Runs started by the outside timer (cron-job.org, trigger=timer) behave like scheduled runs:
# same time windows, no double scans. Only runs started by hand skip those checks.
manual = (os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
          and os.environ.get("ZEN_TRIGGER", "").strip().lower() != "timer")
mode = os.environ.get("ZEN_MODE", "auto").strip().lower()
stamp = now.strftime("%a %m/%d %I:%M %p Central")

# Asia-session futures scans, Sunday-Thursday evenings (Central): one scan per half hour from
# 5:00 PM to midnight. The 15-min watch runs (zen.yml, :04/:19/:34/:49 UTC) carry them: the
# first run at least SCAN_DELAY_MIN into each half hour does the scan (Yahoo's data runs
# ~10 min behind, so a scan right at 5:00 would miss the open); the others just watch.
FUT_WINDOW = (dt.time(17, 0), dt.time(23, 59, 59))
SCAN_DELAY_MIN = 10
ASIA_DAYS = (6, 0, 1, 2, 3)   # Sun, Mon, Tue, Wed, Thu


def in_asia_watch():
    """Sun-Thu 5:00 PM to 2:00 AM Central: open futures setups get checked for a failed retest."""
    t, wd = now.time(), now.weekday()
    return (wd in ASIA_DAYS and t >= dt.time(17, 0)) or (wd in (0, 1, 2, 3, 4) and t < dt.time(2, 0))


def futures_slot():
    """'asia open' (5-7 PM) or 'asia mid' (7 PM-midnight) inside the scan window, else None."""
    if now.weekday() not in ASIA_DAYS or not (FUT_WINDOW[0] <= now.time() <= FUT_WINDOW[1]):
        return None
    return "asia open" if now.time() < dt.time(19, 0) else "asia mid"


def futures_key():
    """One futures scan per half hour: '2026-12-06 17:30'."""
    return f"{now:%Y-%m-%d} {now.hour:02d}:{0 if now.minute < 30 else 30:02d}"


def scan_due():
    return now.minute % 30 >= SCAN_DELAY_MIN


if mode == "auto":
    slot = futures_slot()
    done = slot and zen_site.load().get("futures_key") == futures_key()
    if now.weekday() == 5:
        mode = "review"
    elif slot and not done and scan_due():
        mode = "futures"
    elif in_asia_watch():
        mode = "watch"
    elif now.weekday() <= 4:
        mode = "scan"
    else:
        print("Nothing scheduled now (Central):", stamp)
        sys.exit(0)


def capture(fn, *a):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            fn(*a)
        except SystemExit as e:
            print(e)
    return buf.getvalue()


def capture_safe(fn, *a):
    """Like capture, but a futures error is printed instead of failing the whole run."""
    try:
        return capture(fn, *a)
    except Exception as e:
        return f"{fn.__name__} failed: {e}"


def send_evening_alert():
    """Phone alert when the evening (pre-close) picks are ready: the top picks by score,
    each marked with or against the sector flow."""
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic:
        return
    picks = z.LAST_SCAN.get("picks")
    if picks is None or picks.empty:
        title, body = "Zen evening scan: no picks", "Nothing passed the filters. Check the box list on the site."
    else:
        p = picks.copy()
        p["flow"] = p["with_sector"].fillna("") if "with_sector" in p else ""
        p = p.sort_values("score", ascending=False).head(6)
        lines = []
        for _, r in p.iterrows():
            side = "C" if r["side"] == "call" else "P"
            sty = {"short": "short", "lotto": "lottery"}.get(r["style"], "swing")
            flow = {"with": " · with flow", "against": " · against flow"}.get(r["flow"], "")
            lines.append(f"{r['ticker']} {side} {r['strike']:g} {str(r['expiry'])[5:10].replace('-', '/')} "
                         f"${r['mid'] * 100:,.0f} · {sty} {r['score']:.0f}{flow}")
        n_with = int((picks.get("with_sector", "") == "with").sum()) if "with_sector" in picks else 0
        title = f"Zen evening picks ready ({len(picks)}, {n_with} with flow)"
        body = "\n".join(lines) + "\nMarket closes 3:00 PM Central."
    try:
        zf.ntfy_send(topic, title, body, tags="crescent_moon", priority="high")
    except Exception as e:
        print("evening alert failed:", e)


def futures_open():
    """CME Globex hours (Central): Sun 5 PM to Fri 4 PM, closed 4-5 PM each weekday."""
    wd, t = now.weekday(), now.time()
    if wd == 5 or (wd == 6 and t < dt.time(17, 0)) or (wd == 4 and t >= dt.time(16, 0)):
        return False
    return not (dt.time(16, 0) <= t < dt.time(17, 0))


def zenflow_step(alert=True):
    """ZenFlow v2.7.5 A+ signals on 15m and 5m (all hours): log, phone alerts, website.
    The site and report are only rewritten when the log changed, so quiet runs commit nothing."""
    import zen_zenflow as zz
    out = capture_safe(lambda: print(zz.run(zf, now, alert)))
    print(out)
    if zz.LAST.get("changed") or mode == "zenflow":
        open("ZENFLOW.md", "w").write(f"# ZenFlow signals (bot)\n\n{stamp}\n\n```\n{out.strip()}\n```\n")
        try:
            zen_site.update_zenflow(zz, now)
            zen_site.render()
        except Exception as e:
            print("website zenflow update failed:", e)
    return out


if mode == "zenflow":
    zenflow_step(alert=not manual)
    sys.exit(0)

if mode != "review" and os.environ.get("ZEN_MODE", "auto").strip().lower() == "auto" and futures_open():
    zenflow_step()


def laggard_step(force=False):
    """Red-day laggard alert for stock options, ~10 and ~11 AM Central on weekdays (once each)."""
    import zen_laggards as zl
    key = zl.slot(now)
    if not force:
        if key is None or key in zen_site.load().get("lag_keys", []):
            return
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    send = (lambda t, b: zf.ntfy_send(topic, t, b, tags="snail", priority="high")) if topic and not manual \
        else (lambda t, b: print("[alert not sent]", t, "\n" + b))
    print(capture_safe(lambda: print(zl.run(z.yf, now, send))))
    if zl.LAST.get("trade") and not manual:
        import zen_bot
        zen_bot.lag_trade(now, zl.LAST["trade"])
    if not force and key:
        d = zen_site.load()
        d["lag_keys"] = (d.get("lag_keys", []) + [key])[-20:]
        zen_site.save(d)


if mode == "laggards":
    laggard_step(force=True)
    sys.exit(0)

if os.environ.get("ZEN_MODE", "auto").strip().lower() == "auto" and mode != "review":
    laggard_step()
    if now.weekday() <= 4 and dt.time(8, 30) <= now.time() <= dt.time(15, 0):
        import zen_bot
        zen_bot.tick(now)     # paper bot: stops, +100% targets, 2:15 PM same-day exit


if mode in ("orb-test", "orb-volume"):
    import orb_test
    fn = orb_test.run_volume if os.environ.get("ZEN_MODE", "").endswith("volume") else orb_test.run
    out = capture_safe(lambda: print(fn(z.yf, z.DEFAULT_UNIVERSE)))
    fname = "ORB_VOLUME.md" if mode == "orb-volume" else "ORB_TEST.md"
    open(fname, "w").write(f"# Zen ORB test\n\n{stamp}\n\n```\n{out.strip()}\n```\n")
    print(out)
    sys.exit(0)

if mode == "bot":
    # Extra check-ins for the paper bot (stops, expiration-day exits, +100% sell orders).
    import zen_bot
    zen_bot.run(now)
    sys.exit(0)

if mode == "alert-test":
    zf.send_test_alert(now)
    sys.exit(0)


def shadow_step(label):
    """Research only: the target-first scanner (research/zen_quant) on the same Yahoo
    universe and cutoff as this scan. Own process (its frozen code has its own
    zen_scanner.py), own output in research/zen_quant/shadow_log/, no options, no orders,
    no alerts. A failure here is printed and never stops the production scan."""
    import subprocess
    try:
        r = subprocess.run([sys.executable, "research/zen_quant/shadow/yahoo_shadow.py", "--session", label,
                            "--asof", now.isoformat(), "--tickers", ",".join(z.DEFAULT_UNIVERSE)],
                           capture_output=True, text=True, timeout=600)
        print((r.stdout.strip().splitlines() or ["shadow: no output"])[-1])
        if r.returncode:
            print("shadow step failed:", (r.stderr.strip().splitlines() or ["?"])[-1])
    except Exception as e:
        print("shadow step failed:", e)


if mode == "shadow":
    shadow_step("manual")
    sys.exit(0)

if mode == "watch":
    # Every ~15 min in the Asia session: alert when tonight's setup fails (15m close back
    # inside the box past the entry, or the stop is hit). Writes the log only when one fails.
    n = zf.run_watch(now)
    print(f"Watch done ({stamp}): {n} failed-setup alert(s) sent.")
    sys.exit(0)

if mode == "futures":
    slot = futures_slot() or "manual"
    if not manual:
        key = futures_key()
        if zen_site.load().get("futures_key") == key:
            print("Futures already scanned for", key)
            sys.exit(0)
    # This run replaces a 15-min watch run, so do the failed-setup check first.
    if in_asia_watch():
        wout = capture_safe(zf.run_watch, now)
        print(wout.strip() or "Watch: nothing failed.")
    out = capture(zf.run_futures, now, slot)
    open("FUTURES.md", "w").write(
        f"# Zen Futures (Asia session)\n\n**{slot}** · {stamp}\n\n```\n{out.strip()}\n```\n\n"
        "Entry = broken box edge, stop = box 50%, target = next box. "
        "Research tool, not financial advice.\n")
    if zf.LAST_RUN:
        try:
            zen_site.update_futures(zf, now)
            if not manual:
                d = zen_site.load()
                d["futures_key"] = futures_key()
                zen_site.save(d)
        except Exception as e:
            print("website futures update failed:", e)
elif mode == "scan":
    # Midday scan (~11:30) and evening scan (~2:15, before the 3:00 close; Potter's
    # "buy into the overnight" idea). Each is logged with its session so the review can compare.
    session = "pm" if now.time() >= dt.time(14, 0) else "am"
    z.SESSION = session
    if not manual:
        windows = {"am": (dt.time(11, 0), dt.time(13, 30)), "pm": (dt.time(14, 0), dt.time(14, 50))}
        a, b = windows[session]
        if not (a <= now.time() <= b):
            print("Not scan time (Central):", stamp)
            sys.exit(0)
        key = f"{now:%Y-%m-%d} {session}"
        done = zen_site.load().get("scan_keys", [])
        legacy = (session == "am" and os.path.exists("README.md")
                  and f"Scan {now:%Y-%m-%d}" in open("README.md").read())
        if key in done or legacy:
            print("Already scanned:", key)
            sys.exit(0)
    out = capture(z.run_scan, list(z.DEFAULT_UNIVERSE), z.market_today())
    label = "Scan" if session == "am" else "Evening scan"
    body = (f"# Zen Scanner\n\n**{label} {now:%Y-%m-%d}** · {stamp}\n\n"
            f"```\n{out.strip()}\n```\n\n"
            "[Latest weekend review](REVIEW.md) · [Futures](FUTURES.md) · "
            "Research tool, not financial advice.\n")
    open("README.md", "w").write(body)
    if z.LAST_SCAN:
        try:
            zen_site.update_scan(z, now)
        except Exception as e:
            print("website scan update failed:", e)
    if session == "pm":
        send_evening_alert()
    try:
        import zen_bot
        zen_bot.run(now, z.LAST_SCAN.get("picks"), session)
    except Exception as e:
        print("bot step failed:", e)
    if not manual:
        d = zen_site.load()
        d["scan_keys"] = (d.get("scan_keys", []) + [f"{now:%Y-%m-%d} {session}"])[-20:]
        zen_site.save(d)
    shadow_step(session)   # last: after picks, alert, bot and scan key, so it can never delay them
else:
    out = capture(z.run_review, z.market_today())
    fout = capture_safe(zf.run_review, now)
    open("REVIEW.md", "w").write(f"# Zen Review\n\n{stamp}\n\n```\n{out.strip()}\n```\n\n"
                                 f"## Futures\n\n```\n{fout.strip()}\n```\n")
    try:
        zen_site.update_review(z, now)
    except Exception as e:
        print("website review update failed:", e)
    try:
        zen_site.update_futures_review(zf, now)
    except Exception as e:
        print("website futures review update failed:", e)
    out = out + "\n" + fout
try:
    zen_site.render()
except Exception as e:
    print("website render failed:", e)
print(out)
