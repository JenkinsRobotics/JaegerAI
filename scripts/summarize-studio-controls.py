#!/usr/bin/env python3
"""Associate isolated Studio browser actions with controls in the discovery report."""

import argparse
import base64
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit


def read_attachment(attachment, report_path):
    if "body" in attachment:
        return json.loads(base64.b64decode(attachment["body"]))
    return json.loads((report_path.parent / attachment["path"]).read_text())


def test_results(suites, parents=()):
    for suite in suites:
        path = (*parents, suite["title"])
        yield from test_results(suite.get("suites", ()), path)
        for spec in suite.get("specs", ()):
            name = " › ".join((*path, spec["title"]))
            for test in spec["tests"]:
                for attempt, result in enumerate(test["results"], start=1):
                    yield name, attempt, result


def control_key(route, frame, width, control):
    label = control.get("label")
    if not label:
        return None
    classes = set((control.get("className") or "").split())
    if classes & {"history-open", "history-row"} and re.fullmatch(
        r"New chat(?: [A-Z][a-z]{2} \d{1,2})?(?: ⋯)?", label
    ):
        # Older focus-row snapshots included the display date or menu glyph.
        label = "New chat"
    if "workspace-file-name" in classes and label.startswith("outputs/workspace-audit-report.txt "):
        label = "outputs/workspace-audit-report.txt"
    if route in {"ai-settings", "ai-settings-settings"} and re.fullmatch(
        r"Revoke folder grant for /(?:[^/]+/)*jaeger-ai-1\.0\.6-[a-z0-9_]{8}/workspace", label
    ):
        # TemporaryDirectory changes this fixture path every time the Gateway starts.
        label = "Revoke folder grant for the isolated audit workspace"
    address = urlsplit(frame)
    view = parse_qs(address.query).get("view", [])
    if route == "ai-logs" and view == ["logs"] and control["tag"] == "summary":
        # A journal disclosure's relative age changes between discovery and replay.
        label = re.sub(r" \d+[smhd] ago(?= \S+$)", "", label, count=1)
    frame = address.path + ("?" + urlencode({"view": view[0]}) if view else "")
    return (route, frame, width, control["tag"], control.get("role"), control.get("type"), label)


def snapshot_key(observation, width, route, frame, state):
    url = urlsplit(frame)
    query = parse_qsl(url.query, keep_blank_values=True)
    if any(name == "foundation" for name, _ in query):
        # The host's default theme is incidental to a named control state.
        query = [(name, value) for name, value in query if name != "theme"]
    surface = url._replace(query=urlencode(query)).geturl()
    return observation["test"], width, route, surface, state


def inventory_states(kind, data):
    """Yield control snapshots with their actual viewport and UI state."""
    if kind == "interaction-inventory" and not isinstance(data, dict):
        return  # Older interaction reports did not record the viewport.
    width = data["width"]
    for snapshot in data["report"]:
        if kind == "control-inventory":
            surface = snapshot["surface"]
            if surface == "route":
                state = "default"
            elif surface == "rail" and "frames" in snapshot:
                state = "rail: " + snapshot["section"]
            else:
                continue
            for frame in snapshot["frames"]:
                yield width, snapshot["id"], frame["path"], state, frame["controls"]
        elif kind == "state-control-inventory":
            yield width, snapshot["route"], snapshot["frame"], snapshot["state"], snapshot["controls"]
        elif snapshot["kind"] == "disclosure" and snapshot["controls"]:
            state = f'disclosure {snapshot["index"] + 1}: {snapshot["label"]}'
            yield width, snapshot["route"], snapshot["frame"], state, snapshot["controls"]


def control_group_key(sighting, index):
    control = sighting["control"]
    if not control.get("label") or sighting["association"] == "ambiguous label in snapshot":
        return ("individual sighting", index)
    route, frame, width, tag, role, kind, label = control_key(
        sighting["route"], sighting["frame"], sighting["width"], control
    )
    classes = set((control.get("className") or "").split())
    section = control.get("panelSection")
    if frame == "/":
        if classes & {"nx-cat", "nx-brand", "nx-head-btn"}:
            return ("shared shell", width, tag, role, kind, label)
        if section and classes & {"nx-caption", "nx-row", "nx-panel-search"}:
            return ("section navigation", width, section, tag, role, kind, label)
    return ("page and state", route, frame, width, sighting["state"],
            tag, role, kind, label, control.get("testId"), control.get("id"))


def group_controls(sightings, actions, checks):
    groups = {}
    navigation_checks = defaultdict(list)
    page_checks = defaultdict(list)
    for check_index, check in enumerate(checks):
        if check["test_status"] != "passed" or not isinstance(check["details"], dict):
            continue
        details = check["details"]
        if check["name"] == "sidebar-navigation-results":
            for result_index, result in enumerate(details["results"]):
                if result.get("kind") and result["expected"] == result["observed"]:
                    section = None if result["kind"] == "section" else result["section"]
                    key = (details["width"], section, result["kind"], result["label"])
                    navigation_checks[key].append([check_index, result_index])
        elif check["name"] == "tool-switch-results":
            for result_index, result in enumerate(details["results"]):
                if result["changed"] and result["restored"]:
                    key = (details["route"], details["width"], "input", "checkbox", result["name"])
                    page_checks[key].append([check_index, result_index])
        elif check["name"] in {"capability-link-results", "settings-link-results"} and details.get("route"):
            for result_index, result in enumerate(details["results"]):
                if result["expected"] == result["observed"]:
                    key = (details["route"], details["width"], "a", None, result["label"])
                    page_checks[key].append([check_index, result_index])

    for index, sighting in enumerate(sightings):
        key = control_group_key(sighting, index)
        group = groups.setdefault(key, [])
        group.append(index)

    for key, indexes in groups.items():
        first = sightings[indexes[0]]
        control = first["control"]
        classes = set((control.get("className") or "").split())
        check_kind = None
        if key[0] == "shared shell" and "nx-cat" in classes and control["label"].endswith(" section"):
            check_kind = "section"
        elif key[0] == "section navigation" and "nx-caption" in classes:
            check_kind = "caption"
        elif key[0] == "section navigation" and "nx-row" in classes:
            check_kind = "row"
        check_key = (first["width"], control.get("panelSection"), check_kind, control["label"])
        passing_actions = sorted({
            action_index for index in indexes for action_index in sightings[index]["action_indexes"]
            if actions[action_index]["test_status"] == "passed"
        })
        verified_checks = navigation_checks.get(check_key, [])
        verified_page_checks = []
        if key[0] == "page and state" and urlsplit(first["frame"]).path == "/":
            page_key = (first["route"], first["width"], control["tag"], control.get("type"), control["label"])
            verified_page_checks = page_checks.get(page_key, [])
        associations = Counter(sightings[index]["association"] for index in indexes)
        evidence = "no passing action"
        if verified_checks:
            evidence = "verified sidebar behavior"
        elif verified_page_checks:
            evidence = "verified page behavior"
        elif passing_actions:
            evidence = "action in passing test"
        elif associations["disabled in snapshot"] == len(indexes):
            evidence = "disabled in all sightings"
        elif key[0] == "individual sighting":
            evidence = "unresolved control identity"
        yield {
            "scope": key[0],
            "width": first["width"],
            "label": control["label"],
            "section": control.get("panelSection"),
            "routes": sorted({sightings[index]["route"] for index in indexes}),
            "sighting_indexes": indexes,
            "associations": dict(associations),
            "evidence": evidence,
            "passing_action_indexes": passing_actions,
            "verified_sidebar_check_indexes": verified_checks,
            "verified_page_check_indexes": verified_page_checks,
        }


def summarize(report_path, extra_reports=()):
    actions, discoveries, other_checks = [], [], []
    matches = defaultdict(list)
    runs = {}
    for source in (report_path, *extra_reports):
        report = json.loads(source.read_text())
        runs[str(source)] = report.get("stats", {})
        for name, attempt, result in test_results(report["suites"]):
            observation = {"report": str(source), "test": name, "attempt": attempt, "test_status": result["status"]}
            for attachment in result.get("attachments", ()):
                kind = attachment["name"]
                if kind == "observed-control-actions":
                    data = read_attachment(attachment, source)
                    for action in data["actions"]:
                        key = control_key(action["route"], action["frame"], action["width"], action)
                        if key:
                            matches[key].append(len(actions))
                        actions.append({**observation, **action})
                elif attachment.get("contentType") == "application/json":
                    if kind in {"state-control-inventory", "interaction-inventory"} or (
                        source == report_path and kind == "control-inventory"
                    ):
                        data = read_attachment(attachment, source)
                        discoveries.extend((observation, *snapshot) for snapshot in inventory_states(kind, data))
                        if kind == "interaction-inventory":
                            other_checks.append({**observation, "name": kind, "details": data})
                    elif kind.endswith("-results"):
                        other_checks.append({**observation, "name": kind, "details": read_attachment(attachment, source)})

    sightings = []
    states = []
    counts = Counter()
    counts_by_state = defaultdict(Counter)
    counts_by_route = defaultdict(Counter)
    state_widths = defaultdict(set)
    indexed_actions = set()
    snapshot_sources = {}
    superseded_snapshots = []
    for observation, width, route, frame, state, _ in discoveries:
        if observation["test_status"] == "passed":
            key = snapshot_key(observation, width, route, frame, state)
            snapshot_sources.setdefault(key, observation["report"])
    for observation, width, route, frame, state, controls in discoveries:
        key = snapshot_key(observation, width, route, frame, state)
        primary_source = snapshot_sources.get(key)
        if primary_source and observation["report"] != primary_source:
            superseded_snapshots.append({
                "route": route, "frame": frame, "width": width, "state": state,
                "snapshot": observation, "superseded_by": primary_source,
            })
            continue
        category = "default" if state == "default" else state.split(":", 1)[0].split(" ", 1)[0]
        state_widths[category].add(width)
        state_index = len(states)
        states.append({
            "route": route, "frame": frame, "width": width, "state": state,
            "snapshot": observation, "control_count": len(controls),
        })
        keys = [control_key(route, frame, width, control) for control in controls]
        duplicates = Counter(keys)
        ids = Counter((key, control.get("id")) for control, key in zip(controls, keys) if control.get("id"))
        test_ids = Counter((key, control.get("testId")) for control, key in zip(controls, keys) if control.get("testId"))
        for control, key in zip(controls, keys):
            references = []
            identity_field = None
            if duplicates[key] > 1:
                if ids[(key, control.get("id"))] == 1:
                    identity_field = "id"
                elif test_ids[(key, control.get("testId"))] == 1:
                    identity_field = "testId"
            if control["disabled"]:
                outcome = "disabled in snapshot"
            elif not key:
                outcome = "no matching label"
            elif duplicates[key] > 1 and not identity_field:
                outcome = "ambiguous label in snapshot"
            else:
                references = matches.get(key, [])
                if identity_field:
                    references = [i for i in references if actions[i].get(identity_field) == control[identity_field]]
                outcome = "no associated action"
                if references:
                    indexed_actions.update(references)
                    outcome = (
                        "action in passing test" if any(actions[i]["test_status"] == "passed" for i in references)
                        else "action in unsuccessful test"
                    )
            counts[outcome] += 1
            counts_by_state[category][outcome] += 1
            counts_by_route[route][outcome] += 1
            sightings.append({
                "route": route, "frame": frame, "width": width, "state": state, "state_index": state_index,
                "snapshot_test_status": observation["test_status"],
                "control": control, "association": outcome, "action_indexes": references,
            })
    groups = list(group_controls(sightings, actions, other_checks))
    return {
        "interpretation": (
            "Associations use matching route, frame, viewport, element type and label across states. "
            "A matching event does not verify the control outcome or identify the state where the event occurred. "
            "Unmatched action indexes can indicate controls or contexts missing from discovery. "
            "For repeat snapshots from the same test and state, the first passing report takes precedence. "
            "Control groups collect repeated sightings at the same viewport without changing individual associations. "
            "Verified check pairs point to an explicit check and its result for that group. "
            "Each such check verifies the recorded behavior in the tested state only."
        ),
        "playwright_runs": runs,
        "counts": dict(sorted(counts.items())),
        "counts_by_route": {route: dict(sorted(totals.items())) for route, totals in sorted(counts_by_route.items())},
        "counts_by_state": {state: dict(sorted(totals.items())) for state, totals in sorted(counts_by_state.items())},
        "widths_by_state": {state: sorted(widths) for state, widths in sorted(state_widths.items())},
        "states": states,
        "superseded_snapshots": superseded_snapshots,
        "unmatched_action_indexes": sorted(set(range(len(actions))) - indexed_actions),
        "observed_actions": actions,
        "controls": sightings,
        "group_counts": dict(sorted(Counter(group["evidence"] for group in groups).items())),
        "control_groups": groups,
        "explicit_checks": other_checks,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("playwright_report", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--actions-from", type=Path, action="append", default=[],
                        help="Include additional evidence, ordered newest to oldest when repeating the same test.")
    args = parser.parse_args()
    summary = summarize(args.playwright_report, args.actions_from)
    args.output.write_text(json.dumps(summary, indent=2) + "\n")
    print(f"Studio control evidence: {args.output} ({len(summary['controls'])} sightings, {len(summary['observed_actions'])} action records)")


if __name__ == "__main__":
    main()
