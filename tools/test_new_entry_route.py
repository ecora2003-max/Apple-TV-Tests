import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import new_entry_route as route
import search_route
from test_search_route import event


TOP_NEW = ("TAB", "NEW", "SECOND")
READY = ("READY", "CARD", 100001, 1)
FOCUSED = ("FOCUSED", "CARD", 100002, 2)
CONTEXT = (88, 100000)
NATIVE_TOP = {"role": 1, "clickable": 1, "confirmed_ns": 10000}


def line(ms, pid, state, kind, tag=route.ENTRY_TAG):
    return (f"100.{ms:03} {pid} {pid} I {tag}: event=NEW_ENTRY state={state} kind={kind}\n").encode()


def down():
    result = event(TOP_NEW, ("NONE", "NONE", "NONE"))
    result.update(key="DOWN", shortEdge="OTHER_REGION")
    return result


class NewEntryTest(unittest.TestCase):
    def test_trace_summarizes_only_exact_cold_process_and_rejects_replacement_without_absent(self):
        raw = line(1, 88, "READY", "CARD") + line(2, 89, "FOCUSED", "HEADING")
        self.assertEqual(route.parse_entry_trace(raw, *CONTEXT, 100005), READY)
        self.assertEqual(route.parse_entry_trace(raw + line(2, 88, "FOCUSED", "CARD"), *CONTEXT, 100005), FOCUSED)
        self.assertIsNone(route.parse_entry_trace(raw + line(2, 88, "FOCUSED", "HEADING"), *CONTEXT, 100005))
        self.assertIsNone(route.parse_entry_trace(raw + line(2, 88, "ABSENT", "CARD"), *CONTEXT, 100005))

    def test_expected_top_dpad_down_edge_must_be_consumed(self):
        self.assertTrue(route.compatible_down([down()], TOP_NEW))
        self.assertFalse(route.compatible_down([{**down(), "handled": "false"}], TOP_NEW))
        self.assertFalse(route.compatible_down([{**down(), "shortEdge": "STOP"}], TOP_NEW))
        self.assertFalse(route.compatible_down([down()], search_route.MENU))

    def test_no_ready_rendered_main_stops_before_first_right(self):
        with patch.object(search_route, "cold_context", return_value=CONTEXT), \
             patch.object(search_route, "await_role") as observe:
            runner = SimpleNamespace(app_window=lambda tv: True)
            result = search_route.drive_search_steps(None, runner, None, lambda: True, {}, Path("."),
                                                     Path("."), [], "NEW", Mock(), Mock(),
                                                     start_guard=lambda context: None)
        self.assertEqual(result, 12)
        observe.assert_not_called()

    def complete(self, entry_states, top_state, end_state=FOCUSED, native_post=None):
        report = {"direction_inputs": 2, "route_valid_screen_pairs": 3}
        visual = SimpleNamespace(inject=Mock(return_value=[[2, 3]]))
        runner = SimpleNamespace(app_window=lambda tv: True, device_ns=lambda *_: 10010)
        with patch.object(route, "entry_snapshot", side_effect=entry_states), \
             patch.object(route, "snapshot", return_value=top_state), \
             patch.object(route, "wait_entry_focus", return_value=end_state), \
             patch.object(route, "confirmed_native", return_value=native_post), \
             patch.object(route, "save_screen_pair", return_value=1):
            code = route.complete_entry(None, runner, visual, lambda: True, report, Path("."),
                                        CONTEXT, READY, TOP_NEW, 1, [], NATIVE_TOP, [])
        return code, report, visual.inject

    def test_ready_invalidation_or_changed_top_does_not_send_down(self):
        for entry, top in ((None, (TOP_NEW, 1, [])), (READY, (TOP_NEW, 2, []))):
            code, _, inject = self.complete([entry], top)
            self.assertEqual(code, 13)
            inject.assert_not_called()

    def test_one_down_has_matching_post_state_and_capture(self):
        code, report, inject = self.complete([READY, FOCUSED, FOCUSED], (TOP_NEW, 1, []),
                                            native_post={"role": 4})
        self.assertEqual(code, 9)
        self.assertEqual((report["route_entry_down"], report["route_entry_focused_kind"],
                          report["route_entry_post_native"], report["route_valid_screen_pairs"]),
                         (1, 2, 1, 4))
        inject.assert_called_once()
        self.assertEqual(inject.call_args.args[1], ["KEYCODE_DPAD_DOWN"])

    def test_owned_log_focus_without_native_post_is_partial(self):
        code, report, inject = self.complete([READY], (TOP_NEW, 1, []), native_post={"role": 1})
        self.assertEqual(code, 15)
        self.assertEqual(report["route_entry_consumed"], 1)
        self.assertNotIn("route_entry_post_native", report)
        inject.assert_called_once()


if __name__ == "__main__":
    unittest.main()
