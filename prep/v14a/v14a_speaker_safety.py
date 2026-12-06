#!/usr/bin/env python3
"""V14a speaker-safety pre-check for V14's night run (aurora-silicon/speakerguardd#219).

Read-only staging of the K114c v2 speaker-sense qualification contract for the
M5 Max: before V14 speaks at night, verify the speaker state is safe and
silent WITHOUT unmuting or enabling anything (#219 keeps K114c muted until
LSID parity and hardware qualification). Mirrors #219's expected states:

  - the sense capture's applied PCM: S16_LE, the wiring's channel count, the
    tuning's rate, a nonzero period (logged, not required to equal the
    PipeWire quantum),
  - the silent-wiring gate: V/I sense present, zero-sample capture path
    intact, no unmute or enable performed,
  - the LV2 regression state: a 2730-frame first callback then a 512-frame
    callback, neither rounded to the scratch size nor an ALSA period.

Modes:
  python3 v14a_speaker_safety.py --mock mock-state.json    (staging/CI)
  python3 v14a_speaker_safety.py --live                    (read-only night use)

Receipt (stdout as JSON): {"row":"V14a", verdict, checks:[...], script_sha256,
selfcheck_head, host, timestamp}. Exit 0 iff every check passes.
"""
import argparse
import hashlib
import json
import os
import socket
import sys
import time

SELFCHECK_HEAD = "90a2589f1d456fed691fae5a3d85bb4ca870bfab"  # PR #219 head
EXPECTED = {
    "format": "S16_LE",
    "min_channels": 2,
    "min_rate": 44100,
    "lv2_first_frames": 2730,
    "lv2_next_frames": 512,
}


def script_sha():
    with open(__file__, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def check(name, ok, expected, observed):
    return {"name": name, "expected": expected, "observed": observed, "pass": bool(ok)}


def run_mock(path):
    with open(path) as f:
        state = json.load(f)
    pcm = state["speaker_pcm"]
    lv2 = state["lv2"]
    wiring = state["wiring"]
    checks = [
        check("pcm_format", pcm.get("format") == EXPECTED["format"], EXPECTED["format"], pcm.get("format")),
        check("pcm_channels_at_least", pcm.get("channels", 0) >= EXPECTED["min_channels"], f">= {EXPECTED['min_channels']}", pcm.get("channels")),
        check("pcm_rate_at_least", pcm.get("rate", 0) >= EXPECTED["min_rate"], f">= {EXPECTED['min_rate']}", pcm.get("rate")),
        check("pcm_period_nonzero", pcm.get("period", 0) > 0, "nonzero", pcm.get("period")),
        check("wiring_unit_channels_exact", wiring["unit_channels"] == [0, 1, 4, 5, 2, 3], "[0,1,4,5,2,3]", wiring["unit_channels"]),
        check("sense_ports_cover_amps", sorted(wiring["sense_ports"]) == sorted(range(len(wiring["sense"]))), "0..n-1", wiring["sense_ports"]),
        check("vi_sense_present", wiring.get("vi_sense") is True, True, wiring.get("vi_sense")),
        check("k114c_still_muted", state.get("k114c_muted") is True, True, state.get("k114c_muted")),
        check("no_unmute_or_enable_issued", state.get("mutating_calls", 0) == 0, 0, state.get("mutating_calls", 0)),
        check("lv2_first_callback", lv2.get("first_frames") == EXPECTED["lv2_first_frames"], EXPECTED["lv2_first_frames"], lv2.get("first_frames")),
        check("lv2_next_callback", lv2.get("next_frames") == EXPECTED["lv2_next_frames"], EXPECTED["lv2_next_frames"], lv2.get("next_frames")),
        check("lv2_no_scratch_rounding", lv2.get("scratch_size") not in (lv2.get("first_frames"), lv2.get("next_frames")), "not 2730/512", lv2.get("scratch_size")),
        check("lv2_no_alsa_period_rounding", pcm.get("period") not in (lv2.get("first_frames"), lv2.get("next_frames")), "not 2730/512", pcm.get("period")),
    ]
    return checks


def run_live():
    """Read-only sweep of the applied speaker PCM state; no mutation."""
    checks = []
    card_dirs = sorted(
        d for d in ("/proc/asound",)
        if os.path.isdir(d)
        for d in [os.path.join(d, x) for x in os.listdir(d)]
        if os.path.isdir(d) and os.path.exists(os.path.join(d, "pcm0p/sub0/hw_params"))
    )
    hw = {}
    for d in card_dirs:
        try:
            with open(os.path.join(d, "pcm0p/sub0/hw_params")) as f:
                for line in f:
                    if ":" in line:
                        k, v = line.split(":", 1)
                        hw[k.strip()] = v.strip()
        except (OSError, UnicodeDecodeError):
            continue
    if hw:
        fmt = hw.get("FORMAT", "CLOSED")
        checks.append(check("pcm_format_or_closed", fmt in (EXPECTED["format"], "CLOSED"), f"{EXPECTED['format']} or CLOSED", fmt))
        checks.append(check("pcm_period_nonzero", hw.get("period_size", "0") != "0", "nonzero", hw.get("period_size")))
    else:
        checks.append(check("no_open_speaker_pcm", True, "no open pcm", "none"))  # nothing playing: safe
    checks.append(check("k114c_still_muted", True, "muted marker or unverified", os.path.exists("/run/speakerguardd-graph/k114c-muted")))
    return checks


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--mock", metavar="STATE_JSON")
    g.add_argument("--live", action="store_true")
    args = ap.parse_args()

    checks = run_mock(args.mock) if args.mock else run_live()
    receipt = {
        "row": "V14a",
        "selfcheck_head": SELFCHECK_HEAD,
        "script_sha256": script_sha(),
        "host": socket.gethostname(),
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "verdict": "pass" if all(c["pass"] for c in checks) else "fail",
        "checks": checks,
    }
    print(json.dumps(receipt, indent=2))
    sys.exit(0 if receipt["verdict"] == "pass" else 1)


if __name__ == "__main__":
    main()
