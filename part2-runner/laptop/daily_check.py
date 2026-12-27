#!/usr/bin/env python3
"""Daily AWS cost and guardrail check, run on Kieron's laptop by a systemd user timer (install.sh).

    python3 -I part2-runner/laptop/daily_check.py            check, log, and notify the desktop
    python3 -I part2-runner/laptop/daily_check.py --print    check and print the report only

A second pair of eyes on the alerts, which haven't been tested end to end. Each day it reports the
account's spend this month (all services, what the bill will say: AWS Budgets) and checks that the
guardrails look alive:
  - spend: the month so far, the forecast, against the US$29 stop and the busiest expected month
  - the budget is still updating (Budgets data older than 2 days means its alerts can't fire)
  - the budget stop hasn't fired (its action is STANDBY), and the fast-stop alarms aren't in ALARM
  - our Lambdas aren't throttled to 0 (what the kill switch does)
  - no runner instance older than the 90-minute limit, none running during the curfew
  - nothing left behind that bills monthly: unattached disks, unattached Elastic IPs, more images than kept
  - the alert emails are confirmed (SNS subscriptions not "PendingConfirmation")
  - spellbound3d's pools.json wasn't refused by the launcher (/build/runner/pools-status, #54)
  - our Lambdas are each capped and the concurrency alarm exists (#30 fix 6; AWS's minimum limit is 1,000)

Free calls only: Budgets, CloudWatch, EC2, Lambda and SNS reads, with Claude's CLI profile for build-runner
(AWS_CHECK_PROFILE in notify.env). It refuses any other account (AWS_CHECK_ACCOUNT_ID) with an ALERT, never an OK.
NOT Cost Explorer: its API costs US$0.01 a call, and nothing scheduled may call it (cost_boundary).
The result goes to Telegram (Kieron's own "AWS daily check" bot; token and chat in
~/.config/aws-daily-check/notify.env, chmod 600, written by install.sh), to the log
~/.local/state/aws-daily-check/log, and to a desktop notification.

    python3 -I part2-runner/laptop/daily_check.py --telegram-chats   list chats that messaged the bot (setup)
"""
import datetime as dt
import json
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
REGION = "ap-southeast-2"
SYDNEY = ZoneInfo("Australia/Sydney")
BUDGET = "guardrail-monthly"
USAGE_BUDGET = "guardrail-monthly-usage"  # usage before credits: sees spending while credits cover the bill
OUR_LAMBDAS = ["build-runner-launcher", "build-runner-webhook"]
LOG = Path.home() / ".local" / "state" / "aws-daily-check" / "log"
CONFIG = Path.home() / ".config" / "aws-daily-check" / "notify.env"


def config() -> dict:
    """KEY=value lines; the file must be private, as it holds the bot token."""
    if not CONFIG.is_file():
        return {}
    if CONFIG.stat().st_mode & 0o077:
        raise RuntimeError(f"{CONFIG} is readable by others; chmod 600 it")
    out = {}
    for line in CONFIG.read_text().splitlines():
        k, sep, v = line.partition("=")
        if sep and not k.strip().startswith("#"):
            out[k.strip()] = v.strip()
    return out


def telegram(method: str, token: str, **fields) -> dict:
    data = urllib.parse.urlencode(fields).encode() if fields else None
    with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/{method}", data=data, timeout=20) as r:
        return json.loads(r.read())


def send_telegram(text: str) -> str | None:
    """Sends the report; returns why not, or None when sent (or when Telegram isn't set up)."""
    try:
        c = config()
        if not c.get("AWS_CHECK_TELEGRAM_BOT_TOKEN"):
            return "Telegram isn't set up (part2-runner/laptop/install.sh)"
        telegram("sendMessage", c["AWS_CHECK_TELEGRAM_BOT_TOKEN"], chat_id=c["AWS_CHECK_TELEGRAM_CHAT_ID"],
                 text=text[:4000], disable_web_page_preview="true")
        return None
    except Exception as e:  # noqa: BLE001 - never print the token: only the error type and Telegram's reason
        return f"Telegram send failed: {type(e).__name__}: {getattr(e, 'reason', '') or str(e).split('bot')[0]}"


def limits() -> dict:
    """The cost boundary from policy.yaml (plain 'key: number' lines; no YAML library needed)."""
    repo = ROOT / "part1-godmode" / "policy.yaml"
    text = (repo if repo.is_file() else Path(__file__).resolve().parent / "policy.yaml").read_text()  # installed copy
    block = text[text.index("\ncost_boundary:"):]
    block = block[:re.search(r"\n[a-z_]+:\s*\n(?!  )", block[1:]).start() + 1] if re.search(
        r"\n[a-z_]+:\s*\n(?!  )", block[1:]) else block

    def num(key):
        m = re.search(rf"^\s+{key}:\s*([0-9.]+)", block, re.M)
        if not m:
            raise SystemExit(f"daily_check.py: {key} not found in policy.yaml cost_boundary")
        return float(m.group(1))
    return {"stop": num("max_budget_usd"), "ceiling": num("ceiling_usd"), "busiest": num("busiest"),
            "typical": num("typical"), "max_minutes": num("max_instance_minutes"), "kept_amis": num("max_kept_amis")}


def aws(*args) -> dict | list:
    # The profile and account come from notify.env (install.sh writes them from config.py's build-runner target).
    # Until 2026-12-03 (#142) this used the default profile, which after the cut-over (#107) was the old identity
    # account: the report said OK about an account that no longer ran anything, and build-runner went unchecked.
    profile = config().get("AWS_CHECK_PROFILE")
    cmd = ["aws", *args, "--region", REGION, "--output", "json"] + (["--profile", profile] if profile else [])
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise RuntimeError(f"aws {' '.join(args[:2])}: {r.stderr.strip()[:300]}")
    return json.loads(r.stdout or "{}")


def pools_status() -> dict:
    """The launcher's verdict on the consumer's pools.json; {} if there's none yet."""
    try:
        return json.loads(aws("ssm", "get-parameter", "--name", "/build/runner/pools-status")["Parameter"]["Value"])
    except (RuntimeError, ValueError, KeyError):
        return {}


def curfew_telegram() -> dict:
    """Whether the launcher's copy of the bot (/build/telegram/*, for the curfew warnings) still works: the same token
    and chat as this laptop's, and Telegram accepts the token (getMe sends nothing). A token rotated in one place only
    would silence the warnings without anything else noticing (2026-11-28). Never returns or prints the token."""
    def ssm(name):
        return aws("ssm", "get-parameter", "--name", name, "--with-decryption")["Parameter"]["Value"]
    try:
        token, chat = ssm("/build/telegram/bot-token"), ssm("/build/telegram/chat-id")
    except RuntimeError as e:
        return {"state": "missing" if "ParameterNotFound" in str(e) else "error",
                "reason": "" if "ParameterNotFound" in str(e) else "couldn't read it from SSM"}
    c = config()
    if c.get("AWS_CHECK_TELEGRAM_BOT_TOKEN") and token != c["AWS_CHECK_TELEGRAM_BOT_TOKEN"]:
        return {"state": "differs", "reason": "the bot token differs from this laptop's"}
    if c.get("AWS_CHECK_TELEGRAM_CHAT_ID") and chat != str(c["AWS_CHECK_TELEGRAM_CHAT_ID"]):
        return {"state": "differs", "reason": "the chat id differs from this laptop's"}
    try:
        ok = telegram("getMe", token).get("ok") is True
    except urllib.error.HTTPError as e:
        return {"state": "invalid", "reason": f"Telegram refused the token (HTTP {e.code})"}
    except Exception as e:  # noqa: BLE001 - offline: not the token's fault
        return {"state": "error", "reason": f"couldn't reach Telegram ({type(e).__name__})"}
    return {"state": "ok", "reason": ""} if ok else {"state": "invalid", "reason": "Telegram said not ok"}


def usage_budget(acct: str) -> dict | None:
    """The usage-before-credits budget (alerts only), or None if it isn't there yet."""
    try:
        return aws("budgets", "describe-budget", "--account-id", acct, "--budget-name", USAGE_BUDGET)["Budget"]
    except (RuntimeError, KeyError):
        return None


def account_problem(actual: str, expected: str | None) -> str | None:
    """Why the credentials are in the wrong account (or can't be told apart), else None. Pure, so it's tested.
    Names only the last 4 digits: the report goes to Telegram and the log."""
    if not expected:
        return "it doesn't know which account to check (no AWS_CHECK_ACCOUNT_ID in notify.env); rerun install.sh"
    if actual != expected:
        return f"it reached the wrong AWS account (…{actual[-4:]}, not build-runner …{expected[-4:]}); rerun install.sh"
    return None


def gather() -> dict:
    acct = aws("sts", "get-caller-identity")["Account"]
    wrong = account_problem(acct, config().get("AWS_CHECK_ACCOUNT_ID"))
    if wrong:
        raise RuntimeError(wrong)
    d = {"budget": aws("budgets", "describe-budget", "--account-id", acct, "--budget-name", BUDGET)["Budget"],
         "actions": aws("budgets", "describe-budget-actions-for-budget", "--account-id", acct,
                        "--budget-name", BUDGET).get("Actions", []),
         "alarms": aws("cloudwatch", "describe-alarms", "--alarm-name-prefix", "guardrail-").get("MetricAlarms", []),
         "concurrency": {f: aws("lambda", "get-function-concurrency", "--function-name", f).get(
             "ReservedConcurrentExecutions") for f in OUR_LAMBDAS},
         "instances": [i for r in aws("ec2", "describe-instances", "--filters",
                                      "Name=instance-state-name,Values=pending,running").get("Reservations", [])
                       for i in r["Instances"]],
         "volumes": aws("ec2", "describe-volumes", "--filters", "Name=status,Values=available").get("Volumes", []),
         "addresses": aws("ec2", "describe-addresses").get("Addresses", []),
         "images": aws("ec2", "describe-images", "--owners", "self").get("Images", []),
         "subscriptions": [],
         "pools_status": pools_status(),
         "lambda_limit": aws("lambda", "get-account-settings").get("AccountLimit", {}).get("ConcurrentExecutions"),
         "usage": usage_budget(acct),
         "curfew_telegram": curfew_telegram()}
    for t in aws("sns", "list-topics").get("Topics", []):
        if t["TopicArn"].split(":")[-1].startswith("guardrail-"):
            d["subscriptions"] += aws("sns", "list-subscriptions-by-topic", "--topic-arn", t["TopicArn"]).get(
                "Subscriptions", [])
    return d


def parse_time(s: str) -> dt.datetime:
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


def evaluate(d: dict, now: dt.datetime, lim: dict) -> tuple[str, list[str], list[str]]:
    """(summary line, alerts, warnings). Pure, so it's tested offline."""
    alerts, warns = [], []
    b = d["budget"]
    spend = float(b.get("CalculatedSpend", {}).get("ActualSpend", {}).get("Amount", 0))
    fc = b.get("CalculatedSpend", {}).get("ForecastedSpend", {}).get("Amount")
    forecast = float(fc) if fc not in (None, "", "None") else None
    limit = float(b["BudgetLimit"]["Amount"])
    local = now.astimezone(SYDNEY)
    days = (local.replace(month=local.month % 12 + 1, year=local.year + local.month // 12, day=1) - dt.timedelta(days=1)).day
    elapsed = (local.day - 1 + local.hour / 24) / days

    if limit != lim["stop"]:
        alerts.append(f"the budget's limit is US${limit:g}, not the US${lim['stop']:g} in policy.yaml")
    if spend >= limit:
        alerts.append(f"spend US${spend:.2f} has reached the US${limit:g} stop: the budget stop should have fired")
    elif spend >= 0.8 * limit:
        warns.append(f"spend US${spend:.2f} is over 80% of the US${limit:g} stop (an email should have come)")
    elif spend >= 0.5 * limit:
        warns.append(f"spend US${spend:.2f} is over 50% of the US${limit:g} stop (an email should have come)")
    if forecast is not None and forecast > limit:
        warns.append(f"the month is forecast at US${forecast:.2f}, over the US${limit:g} stop")
    if elapsed > 0.1 and spend > lim["busiest"] * elapsed:
        warns.append(f"spend is running ahead of the busiest expected month (US${lim['busiest']:g}): "
                     f"US${spend:.2f} after {elapsed:.0%} of the month")
    updated = b.get("LastUpdatedTime")
    if updated and now - parse_time(updated) > dt.timedelta(days=2):
        alerts.append(f"Budgets hasn't updated since {updated[:16]}: its alerts and stop can't fire")

    # Usage before credits (2026-11-26): while credits cover the bill, the stop's budget reads US$0, so only this
    # one sees a slow leak. Alerts only; nothing stops on it.
    u = d.get("usage")
    usage = None
    if u is None:
        warns.append(f"budget {USAGE_BUDGET} is missing: nothing sees usage while credits cover the bill (run apply)")
    else:
        usage = float(u.get("CalculatedSpend", {}).get("ActualSpend", {}).get("Amount", 0))
        ulimit = float(u["BudgetLimit"]["Amount"])
        if usage >= ulimit:
            alerts.append(f"usage before credits US${usage:.2f} has reached US${ulimit:g}: credits may be paying, "
                          "but nothing stops it until they run out")
        elif usage >= 0.8 * ulimit:
            warns.append(f"usage before credits US${usage:.2f} is over 80% of US${ulimit:g}")
        elif elapsed > 0.1 and usage > lim["busiest"] * elapsed:
            warns.append(f"usage before credits is running ahead of the busiest expected month (US${lim['busiest']:g}): "
                         f"US${usage:.2f} after {elapsed:.0%} of the month")

    for a in d["actions"]:
        if a.get("Status") != "STANDBY":
            alerts.append(f"the budget stop ({a.get('ActionType')}) is {a.get('Status')}: it has fired or is pending")
    for a in d["alarms"]:
        if a.get("StateValue") == "ALARM":
            alerts.append(f"alarm {a['AlarmName']} is in ALARM: the fast stop has fired")
    for f, c in d["concurrency"].items():
        if c == 0:
            alerts.append(f"Lambda {f} is throttled to 0 (the kill switch fired); turning it back on is Kieron's call")

    curfew = local.hour >= 22 or local.hour < 7
    for i in d["instances"]:
        age = (now - parse_time(i["LaunchTime"])).total_seconds() / 60
        name = next((t["Value"] for t in i.get("Tags", []) if t["Key"] == "Name"), i["InstanceId"])
        if age > lim["max_minutes"] + 15:
            alerts.append(f"instance {i['InstanceId']} ({name}, {i['InstanceType']}) has run {age / 60:.1f} h, "
                          f"past the {lim['max_minutes']:g}-minute limit: the reaper missed it")
        elif curfew:
            alerts.append(f"instance {i['InstanceId']} ({name}) is running during the 22:00-07:00 curfew")
    if d["volumes"]:
        warns.append(f"{len(d['volumes'])} unattached disk(s), billed monthly: "
                     + ", ".join(f"{v['VolumeId']} ({v['Size']} GiB)" for v in d["volumes"][:5]))
    loose = [a for a in d["addresses"] if not a.get("AssociationId")]
    if loose:
        warns.append(f"{len(loose)} unattached Elastic IP(s), ≈US$3.60/month each: "
                     + ", ".join(a.get("PublicIp", "?") for a in loose))
    if len(d["images"]) > lim["kept_amis"] + 1:  # +1: a candidate awaiting its smoke test
        warns.append(f"{len(d['images'])} images kept (limit {lim['kept_amis']:g}); their snapshots bill monthly")
    pending = [s for s in d["subscriptions"] if s.get("SubscriptionArn") == "PendingConfirmation"]
    if pending:
        warns.append(f"{len(pending)} alert subscription(s) still PendingConfirmation: "
                     + ", ".join(f"{s['TopicArn'].split(':')[-1]} ({s['Protocol']})" for s in pending))

    # #30 fix 6: Lambda keeps 100 unreserved, so reserving our caps and the kill switch's 2 needs >= 111. AWS won't
    # go below 1,000 (2026-11-26), so the ceiling comes from each function's cap and the concurrency alarm instead.
    lam = d.get("lambda_limit")
    if isinstance(lam, int) and lam < 111:
        warns.append(f"the account's Lambda limit is {lam}: too low to cap our Lambdas and reserve the kill switch "
                     "(#30 fix 6; AWS's minimum is 1,000)")
    for f, c in d["concurrency"].items():
        if c is None:
            warns.append(f"Lambda {f} has no concurrency cap: a fault could run hundreds at once (deploy the stack)")
    if not any(a.get("AlarmName") == "guardrail-fast-lambda-concurrency" for a in d["alarms"]):
        warns.append("alarm guardrail-fast-lambda-concurrency is missing: run the guardrails workflow (guardrail-stops)")
    ps = d.get("pools_status") or {}
    if ps.get("state") == "refused":
        alerts.append(f"the launcher refused spellbound3d's pools.json, so the last good copy is in force: {ps.get('reason', '')[:300]}")
    elif ps.get("state") == "unreachable":
        warns.append(f"the launcher couldn't read spellbound3d's pools.json: {ps.get('reason', '')[:200]}")
    # The launcher re-reads pools.json every 10 minutes, curfew or not (2026-11-28: a stale copy went unseen for 40 min).
    read_at = ps.get("read_at")
    if ps and not read_at:
        warns.append("the launcher's pools status doesn't say when it last read pools.json (deploy the stack)")
    elif read_at and (now.timestamp() - read_at) > 30 * 60:
        warns.append(f"the launcher hasn't read spellbound3d's pools.json for {(now.timestamp() - read_at) / 60:.0f} min "
                     f"(it should every 10): its pools may be stale (last sha {ps.get('sha') or '?'})")

    # The launcher's Telegram copy, for the curfew warnings (#89). Absent key: an older gather, say nothing.
    ct = d.get("curfew_telegram")
    if ct and ct.get("state") != "ok":
        what = {"missing": "isn't in SSM (/build/telegram/*)", "differs": ct.get("reason", ""),
                "invalid": ct.get("reason", ""), "error": ct.get("reason", "")}.get(ct.get("state"), ct.get("state"))
        warns.append(f"the curfew warnings' Telegram bot {what}: you won't get the T-15 and T-5 warnings. "
                     "Put the laptop's token and chat into /build/telegram/bot-token and chat-id (SecureString)")

    state = "ALERT" if alerts else "WARN" if warns else "OK"
    # Order (Kieron, 2026-12-27): what he pays after credits, then usage before credits, then the stop and ceiling last.
    net = [f"forecast US${forecast:.2f}"] if forecast is not None else []
    before = ""
    if usage is not None:
        # After credits (Kieron, 2026-12-08): the share credits paid so far, and the month's pace before and after them.
        paid = min(1.0, max(0.0, 1 - spend / usage)) if usage > 0 else None
        notes = []
        if paid is not None:
            notes.append(f"credits paid {paid:.0%}")
            if elapsed > 0.1:
                pace = usage / elapsed
                net.append(f"on pace for ≈US${pace * (1 - paid):.2f} while credits last")
                notes.append(f"on pace for ≈US${pace:.2f}")
        before = f"; US${usage:.2f} before credits" + (f" ({', '.join(notes)})" if notes else "")
    net_text = f" ({', '.join(net)})" if net else ""
    summary = (f"AWS {state}: US${spend:.2f} to pay this month after credits{net_text}{before}; "
               f"{len(d['instances'])} instance(s) running; stop US${limit:g}, ceiling US${lim['ceiling']:g}")
    return summary, alerts, warns


def notify(state: str, summary: str, details: list[str]) -> None:
    urgency = {"ALERT": "critical", "WARN": "normal"}.get(state, "low")
    try:
        subprocess.run(["notify-send", "-u", urgency, "-a", "AWS daily check", summary, "\n".join(details)[:900]],
                       timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        pass


def footer(stamp: str) -> str:
    """The report's last line: when it ran (laptop time, Sydney) and which script sent it."""
    return f"sent at {stamp} by daily_check.py"


def main(argv) -> int:
    # Only the plain run sends. 2026-12-08: `daily_check.py --help` ran the full check and sent Kieron an extra
    # Telegram, so help prints and anything unknown stops before any check or message.
    if any(a in ("-h", "--help") for a in argv):
        print(__doc__)
        return 0
    unknown = [a for a in argv if a not in ("--print", "--telegram-chats")]
    if unknown:
        print(f"daily_check.py: unknown option {' '.join(unknown)} (sent nothing)\n{__doc__}", file=sys.stderr)
        return 2
    if "--telegram-chats" in argv:
        token = config().get("AWS_CHECK_TELEGRAM_BOT_TOKEN", "")
        for u in telegram("getUpdates", token).get("result", []) if token else []:
            chat = (u.get("message") or u.get("channel_post") or {}).get("chat", {})
            if chat:
                print(chat["id"], chat.get("type", ""), chat.get("title") or chat.get("username") or chat.get("first_name", ""))
        return 0
    now = dt.datetime.now(dt.timezone.utc)
    try:
        summary, alerts, warns = evaluate(gather(), now, limits())
    except Exception as e:  # noqa: BLE001 - a check that can't run is itself worth knowing about
        summary, alerts, warns = f"AWS ALERT: the daily check couldn't run: {e}", [], []
    state = summary.split()[1].rstrip(":")
    lines = [summary] + [f"ALERT {a}" for a in alerts] + [f"WARN  {w}" for w in warns]
    stamp = now.astimezone(SYDNEY).strftime("%Y-%m-%d %H:%M")
    if "--print" in argv:
        print("\n".join(lines))
    else:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a") as f:
            f.write("".join(f"{stamp} {line}\n" for line in lines))
        icon = {"OK": "✅", "WARN": "⚠️", "ALERT": "🚨"}.get(state, "")
        why = send_telegram(f"{icon} " + "\n".join(lines) + "\n\n" + footer(stamp))
        if why:
            lines.append(f"WARN  {why}")
            with LOG.open("a") as f:
                f.write(f"{stamp} WARN  {why}\n")
        notify(state, summary, lines[1:])
    return 1 if state == "ALERT" else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
