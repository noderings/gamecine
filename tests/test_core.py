"""python3 -m unittest discover -s tests"""
import os
import unittest

from gamecine import config, events as ev, live
from gamecine.adapters.base import CameraTrack
from gamecine.adapters.xonotic import feed
from gamecine.director import Director, score_event

HERE = os.path.dirname(__file__)
LOG = open(os.path.join(HERE, "fixture_cam1.log")).read().splitlines()


class FeedTest(unittest.TestCase):
    def setUp(self):
        self.evs = feed.parse(LOG)

    def test_types(self):
        self.assertEqual([e.type for e in self.evs], [
            ev.KILL, ev.KILL, ev.FIRST_BLOOD, ev.MULTIKILL, ev.FLAG_TAKEN, ev.FLAG_CAPTURED, ev.SUICIDE, ev.JOIN, ev.KILL])

    def test_kill_fields(self):
        k = self.evs[1]
        self.assertEqual((k.actor, k.target, k.weapon), ("Alice", "Carol", "Vaporizer"))
        self.assertEqual(k.tag("ended_spree"), "4")
        self.assertEqual(self.evs[8].weapon, "rocket")

    def test_flag_tags(self):
        cap = self.evs[5]
        self.assertEqual((cap.actor, cap.tag("team"), cap.tag("seconds")), ("Dave", "RED", "5.09"))

    def test_director_lines_are_not_events(self):
        self.assertFalse(any("DIRECTOR" in (e.actor or "") for e in self.evs))


class ConfigTest(unittest.TestCase):
    def test_set_parses_json(self):
        c = config.load(None, ["audio.music=false", "capture.cameras=4", "edit.transition=cut"])
        self.assertIs(c["audio"]["music"], False)
        self.assertEqual(c["capture"]["cameras"], 4)
        self.assertEqual(c["edit"]["transition"], "cut")

    def test_unknown_key_fails(self):
        with self.assertRaises(KeyError):
            config.load(None, ["render.widht=5"])


class LiveTest(unittest.TestCase):
    def test_cameras_take_different_players(self):
        d = live.LiveDirector(["action", "leader", "streak"], 12)
        d.feed(feed.parse(LOG))
        moves = dict(d.step(now=1000.0))
        self.assertEqual(len(set(moves.values())), len(moves))

    def test_hold(self):
        d = live.LiveDirector(["action"], 12)
        d.feed(feed.parse(LOG)[:1])
        self.assertTrue(d.step(now=1000.0))
        d.feed(feed.parse(LOG)[8:9])
        self.assertFalse(d.step(now=1005.0))   # held
        self.assertTrue(d.step(now=1013.0))

    def test_reset_resends_same_player(self):
        # after a map change the game frees the camera; the same leader must be followed again at once
        d = live.LiveDirector(["leader"], 12)
        d.feed(feed.parse(LOG))
        first = d.step(now=1000.0)
        self.assertTrue(first)
        self.assertFalse(d.step(now=1001.0))
        d.reset(0)
        self.assertEqual(d.step(now=1002.0), first)

    def test_refresh_repeats_unchanged_choice(self):
        d = live.LiveDirector(["leader"], 12, refresh_seconds=20)
        d.feed(feed.parse(LOG))
        first = d.step(now=1000.0)
        self.assertFalse(d.step(now=1015.0))
        self.assertEqual(d.step(now=1021.0), first)   # same player, sent again


class DirectorTest(unittest.TestCase):
    def test_score(self):
        w = config.load()["director"]["weights"]
        evs = feed.parse(LOG)
        self.assertEqual(score_event(evs[0], w), 1)
        self.assertEqual(score_event(evs[1], w), 1 + 4 * 0.5)
        self.assertEqual(score_event(evs[5], w), 4)

    def test_plan_uses_camera_on_actor(self):
        cfg = config.load(None, [])
        evs = feed.parse(LOG)
        tr = CameraTrack(1, "action", follows=[(feed.clock("[20:00:31]"), "Alice"), (feed.clock("[20:00:55]"), "Dave")],
                         media=[(feed.clock("[20:00:00]"), "m1")])
        shots = Director(cfg).plan(evs, [tr], {"m1": ("m1.mp4", 120.0, True)})
        self.assertTrue(shots)
        self.assertEqual({s.following for s in shots}, {"Alice", "Dave"})
        for s in shots:
            self.assertLessEqual(s.duration, cfg["director"]["max_shot_seconds"])
            self.assertGreaterEqual(s.duration, 2)
            self.assertTrue(all(s.following in (e.actor, e.target) for e in s.events))
        self.assertEqual(shots, sorted(shots, key=lambda s: s.t_in))
        # a shot never runs across the camera's switch from Alice to Dave
        switch = feed.clock("[20:00:55]")
        for s in shots:
            self.assertFalse(s.t_in < switch < s.t_out, (s.following, s.t_in, s.t_out))

    def test_follow_span_and_new_map(self):
        tr = CameraTrack(1, "action", follows=[(10, "A"), (20, "A"), (30, "B"), (50, None), (55, "B")])
        self.assertEqual(tr.follow_span(25), (10, 30))
        self.assertEqual(tr.follow_span(40), (30, 50))
        self.assertIsNone(tr.following_at(52))  # after a map change nobody is followed until re-confirmed
        self.assertEqual(tr.follow_span(60), (55, float("inf")))


if __name__ == "__main__":
    unittest.main()
