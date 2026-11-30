import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from xml.etree import ElementTree

import search_route as route


MENU = route.MENU
LIBRARY = ("TAB", "LIBRARY", "FIRST")
SEARCH = ("TAB", "SEARCH", "SECOND")


def event(source, target):
    result = {"key": "RIGHT", "shortEdge": "TOP", "sourcePending": "false"}
    result.update(dict.fromkeys(("topRegistered", "topOwnsInput", "sourceNativeConfirmed", "handled"), "true"))
    for prefix, role in (("source", source), ("shortTarget", target),
                         ("logicalAfter", target), ("confirmed", target)):
        result.update({prefix + suffix: value for suffix, value in zip(("", "Tab", "Ordinal"), role)})
    result.update(pending="false", nativeConfirmed="true")
    return result


def trace_event(stamp, pid, kind, role, focused=True):
    control, tab, ordinal = role
    bounds = " boundsAvailable=true" if kind == "BIND" else ""
    return (f"100.{stamp:03} {pid} {pid} I TVTopNavTrace: event={kind} control={control}"
            f" controlTab={tab} controlOrdinal={ordinal} nativeFocused={str(focused).lower()}{bounds}")


def rows(*lines):
    return ("\n".join(lines) + "\n").encode("ascii")


class SearchRouteTest(unittest.TestCase):
    def test_role_requires_agreeing_bind_and_unique_callback_for_cold_pid(self):
        starting = [trace_event(1, 88, "FOCUS", MENU), trace_event(2, 88, "BIND", MENU)]
        wrong_pid = trace_event(3, 89, "FOCUS", SEARCH)
        self.assertEqual(route.trace_snapshot(rows(*starting, wrong_pid), 88, 100000, 100004)[0], MENU)
        second_role = trace_event(3, 88, "FOCUS", SEARCH)
        self.assertIsNone(route.trace_snapshot(rows(*starting, second_role), 88, 100000, 100004)[0])
        self.assertIsNone(route.trace_snapshot(rows(*starting), 88, 100000, 100001))

    def test_input_is_bound_to_actual_original_next_ordinal(self):
        proof = event(MENU, LIBRARY)
        message = "event=INPUT " + " ".join(key + "=" + proof[key] for key in route.INPUT_FIELDS)
        checked = route.coherent_input(message)
        self.assertEqual(checked, proof)
        self.assertTrue(route.verified_right([checked], MENU, LIBRARY))
        self.assertTrue(route.next_original_tab(MENU, LIBRARY, set()))
        self.assertTrue(route.next_original_tab(LIBRARY, SEARCH, {"LIBRARY"}))
        self.assertFalse(route.next_original_tab(MENU, SEARCH, set()))
        self.assertFalse(route.verified_right([checked], MENU, SEARCH))
        self.assertFalse(route.verified_right([checked, checked, checked], MENU, LIBRARY))

    def test_native_packet_is_strict_shape(self):
        fields = dict(source=5, method=1, attempts=3, clickable=1, role=1, confirmed_ns=1_234)
        raw = rows(*(f"INSTRUMENTATION_RESULT: {name}={value}" for name, value in fields.items()),
                   "INSTRUMENTATION_CODE: -1")
        self.assertEqual(route.parse_native_probe(raw), fields)
        self.assertIsNone(route.parse_native_probe(raw.replace(b"method=1", b"method=2")))
        self.assertIsNone(route.parse_native_probe(raw.replace(b"attempts=3", b"attempts=2")))
        self.assertIsNone(route.parse_native_probe(raw.replace(b"role=1", b"role=4")))

    def test_only_genre_images_in_original_recycler_count(self):
        def node(name, children=""):
            return (f'<node package="{route.PACKAGE}" resource-id="{route.PACKAGE}:id/{name}">'
                    f'{children}</node>')
        fake_image = node("search_landing_tile_image")
        root = ElementTree.fromstring("<hierarchy>" + fake_image + node("dummyView") +
                                      node("floating_search_bar", node("dummyView")) +
                                      node("landing_search_recycler", fake_image * 2) + "</hierarchy>")
        self.assertEqual(route.landing_markers(root), (1, 2, 0))
        self.assertEqual(route.landing_markers(ElementTree.fromstring(
            "<hierarchy>" + fake_image + node("dummyView") + node("search_upsell_cta_button") +
            "</hierarchy>")), (0, 0, 1))

    def drive(self, stages, native, capture=1, changed=None):
        report = dict.fromkeys(route.ROUTE_LIMITS | {"direction_inputs": 7}, 0)
        visual = SimpleNamespace(inject=Mock(return_value=[[0, 1]]))
        runner = SimpleNamespace(app_window=lambda tv: True, device_ns=lambda *_: 1_250)
        with patch.object(route, "cold_context", return_value=(88, 100000)), \
             patch.object(route, "await_role", side_effect=stages), \
             patch.object(route, "snapshot", side_effect=stages if changed is None else changed), \
             patch.object(route, "confirmed_native", side_effect=native), \
             patch.object(route, "save_screen_pair", return_value=capture), \
             patch.object(route, "record_landing", return_value=9):
            route.drive_search(None, runner, visual, lambda: True, report, Path("."), Path("."))
        return report, [call.args[1][0] for call in visual.inject.call_args_list]

    def test_only_clickable_verified_search_authorizes_center(self):
        stages = [(MENU, 1, []), (LIBRARY, 2, [event(MENU, LIBRARY)]),
                  (SEARCH, 3, [event(MENU, LIBRARY), event(LIBRARY, SEARCH)])]
        native = {"role": 1, "clickable": 1, "confirmed_ns": 1_000}
        report, sent = self.drive(stages, [native] * 3)
        self.assertEqual(report["route_trace_edges"], 2)
        self.assertEqual(sent, ["KEYCODE_DPAD_RIGHT", "KEYCODE_DPAD_RIGHT", "KEYCODE_DPAD_CENTER"])
        report, sent = self.drive(stages, [native, native, {**native, "clickable": 0}])
        self.assertEqual(report["route_stop"], 4)
        self.assertNotIn("KEYCODE_DPAD_CENTER", sent)

    def test_invalid_capture_and_trace_race_never_send_input(self):
        stage = [(MENU, 1, [])]
        native = {"role": 1, "clickable": 1, "confirmed_ns": 1_000}
        for capture, changed, expected in ((0, None, 3), (1, [(MENU, 2, [])], 5)):
            with self.subTest(stop=expected):
                report, sent = self.drive(stage, [native], capture, changed)
                self.assertEqual((report["route_stop"], sent), (expected, []))


if __name__ == "__main__":
    unittest.main()
