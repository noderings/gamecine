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
        cfg = config.load(None, ["director.order=\"match\""])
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

    def _duel(self):
        # Top: 4 kills, then dies at 134. Low: 1 kill at 300, dies at 305.
        K = lambda t, a, b: ev.Event(t=t, type=ev.KILL, actor=a, target=b)
        evs = [K(100, "Top", "X"), K(104, "Top", "Y"), K(108, "Top", "Z"), K(130, "Top", "X"), K(134, "Y", "Top"),
               K(300, "Low", "X"), K(305, "Y", "Low")]
        tracks = [CameraTrack(1, "leader", follows=[(0, "Top")], media=[(0, "m1")]),
                  CameraTrack(2, "second", follows=[(0, "Low")], media=[(0, "m2")])]
        media = {"m1": ("m1.mp4", 600.0, True), "m2": ("m2.mp4", 600.0, True)}
        return evs, tracks, media

    def test_shot_leads_in_and_runs_to_the_death(self):
        cfg = config.load(None, [])
        evs, tracks, media = self._duel()
        shots = Director(cfg).plan(evs, tracks, media)
        top = [s for s in shots if s.following == "Top"]
        self.assertTrue(top)
        s = top[-1]
        self.assertGreaterEqual(s.t_out, 134)                      # still on them when they go down
        self.assertLessEqual(s.duration, cfg["director"]["max_shot_seconds"])
        low = [s for s in shots if s.following == "Low"][0]
        self.assertLessEqual(low.t_in, 300 - 10)                   # long lead-in before the kill
        self.assertGreaterEqual(low.t_out, 305)

    def test_rank_order_puts_top_fragger_first(self):
        cfg = config.load(None, ["director.order=\"rank\""])
        evs, tracks, media = self._duel()
        shots = Director(cfg).plan(evs, tracks, media)
        self.assertEqual(shots[0].following, "Top")
        self.assertEqual(shots[-1].following, "Low")
        d = Director(cfg)
        d.candidates(evs, tracks, media)
        self.assertEqual(d.rank, {"Top": 0, "Y": 1, "Low": 2})

    def test_rank_shares_keep_other_players_in(self):
        # Top has far more shots, but Low still gets the share kept for third place
        cfg = config.load(None, ["director.target_seconds=60"])
        K = lambda t, a, b: ev.Event(t=t, type=ev.KILL, actor=a, target=b)
        evs = [K(100 + 60 * i + j, "Top", "X") for i in range(6) for j in (0, 2, 4)] + [K(800, "Y", "Q"), K(801, "Y", "Q"), K(900, "Low", "X")]
        tracks = [CameraTrack(1, "leader", follows=[(0, "Top")], media=[(0, "m1")]),
                  CameraTrack(2, "second", follows=[(0, "Low")], media=[(0, "m2")])]
        media = {"m1": ("m1.mp4", 1200.0, True), "m2": ("m2.mp4", 1200.0, True)}
        shots = Director(cfg).plan(evs, tracks, media)
        self.assertEqual(shots[0].following, "Top")
        self.assertIn("Low", {s.following for s in shots})

    def test_follow_span_and_new_map(self):
        tr = CameraTrack(1, "action", follows=[(10, "A"), (20, "A"), (30, "B"), (50, None), (55, "B")])
        self.assertEqual(tr.follow_span(25), (10, 30))
        self.assertEqual(tr.follow_span(40), (30, 50))
        self.assertIsNone(tr.following_at(52))  # after a map change nobody is followed until re-confirmed
        self.assertEqual(tr.follow_span(60), (55, float("inf")))


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(__import__("shutil").which("ffmpeg"), "needs ffmpeg")
class MatchRenderTest(unittest.TestCase):
    def test_edit_follows_the_rendered_size_not_the_config(self):
        import subprocess, tempfile
        from gamecine.pipeline import Pipeline
        with tempfile.TemporaryDirectory() as d:
            clip = os.path.join(d, "c.mp4")
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=30:duration=1", clip], check=True)
            cfg = config.load(None, ["render.width=1920", "render.height=1080", "render.fps=60"])
            out = Pipeline.match_render(cfg, {"c": (clip, 1.0, False)})
            self.assertEqual((out["render"]["width"], out["render"]["height"], out["render"]["fps"]), (320, 180, 30))
            self.assertEqual(cfg["render"]["width"], 1920)  # the caller's config is left alone
            self.assertIs(Pipeline.match_render(out, {"c": (clip, 1.0, False)}), out)


class ReplayTest(unittest.TestCase):
    def test_replay_windows_go_to_their_own_pass(self):
        from gamecine.adapters.xonotic.adapter import XonoticAdapter
        from gamecine.host import Host
        ad = XonoticAdapter(config.load(None, []), Host())
        script = ad._seek_script([(10, 20), (30, 40, "wide")], "d__w")
        self.assertIn('alias gc_style_2 "slowmo 0.35; chase_active 1', script)
        self.assertNotIn("chase_front 1", script)
        self.assertIn('alias gc_style_1 ""', script)
        self.assertIn("gc_unstyle", script)

    def test_pick_replays_matches_the_shots_big_play(self):
        from gamecine.pipeline import Pipeline
        from gamecine.director import Shot
        cfg = config.load(None, ["director.replays.count=1", "director.replays.enabled=true"])
        peak = ev.Event(t=105, type=ev.KILL, actor="A", target="B")
        mk = lambda score, cam: Shot(cam, "action", "A", "m", "v", True, 0, 90, 120, [peak], peak, score)
        shots = [mk(5, 1), mk(9, 2)]
        replays = [{"camera": 1, "t_in": 101.5, "t_out": 106, "style": "wide", "video": "x"},
                   {"camera": 2, "t_in": 101.5, "t_out": 106, "style": "wide", "video": "y"}]
        self.assertEqual(Pipeline.pick_replays(shots, replays, cfg), {1: replays[1]})


class MapStartTest(unittest.TestCase):
    def test_skip_counts_from_the_recording_not_the_rendered_window(self):
        cfg = config.load(None, [])
        tr = CameraTrack(1, "action", follows=[(0, "A")], media=[(100, "rec__w1")])  # window rendered from 100 s; map began at 0
        kill = ev.Event(t=104, type=ev.KILL, actor="A", target="B")
        media = {"rec__w1": ("v.mp4", 60, True)}
        shots = Director(cfg, {"rec__w1": 0}).candidates([kill], [tr], media)
        self.assertLessEqual(shots[0].t_in, 104)
        self.assertEqual(Director(cfg).candidates([kill], [tr], media), [])  # the old behaviour: the play was cut away



class MomentTest(unittest.TestCase):
    def _k(self, t, a="A", b="B"):
        return ev.Event(t=t, type=ev.KILL, actor=a, target=b, weapon="rocket")

    def test_double_and_triple_kills(self):
        from gamecine import highlights
        evs = [self._k(10), self._k(12, b="C"), self._k(30), self._k(40), self._k(41.5, b="C"), self._k(43, b="D"), self._k(44, a="X")]
        chains = highlights.multikills(evs, 3.0)
        self.assertEqual([len(c) for c in chains], [2, 3])
        tags = highlights.tag(evs, config.load(None, []))
        self.assertEqual([t["type"] for t in tags if t["type"] != "kill"], ["double_kill", "triple_kill"])

    def test_slowmo_goes_inside_the_shot_of_a_confirmed_multikill(self):
        from gamecine.pipeline import Pipeline
        from gamecine.director import Shot
        s = Shot(1, "action", "A", "m", "v", True, 0, 0, 40)
        tag = {"type": "double_kill", "kills": [20, 22], "shot": 0, "confirmed": True}
        slow = {"camera": 1, "t_in": 18.5, "t_out": 22.6, "style": "eyes_slow", "video": "x", "meta": {}}
        self.assertEqual(Pipeline.pick_slowmo([s], [slow], [tag])[0]["t_in"], 18.5)
        self.assertEqual(Pipeline.pick_slowmo([s], [slow], [{**tag, "confirmed": False}]), {})


class RocketCamTest(unittest.TestCase):
    def test_pick_and_follow_the_rocket_that_killed(self):
        from gamecine.adapters.xonotic import rocketcam
        shooter, victim = (0, 0, 0), (1000, 0, 0)
        samples = []
        for i in range(12):
            t = 10 + i * 0.05
            proj = [{"edict": 5, "kind": "rocket", "origin": (i * 90.0, 0, 0), "spawn": 10.0}] if i < 11 else []
            samples.append((t, shooter, {1: (0, 0, -35), 2: victim}, proj))
        tr = rocketcam.pick(samples, 10.5)
        self.assertIsNotNone(tr)
        kf = rocketcam.keyframes(tr, 30, 0.2)
        self.assertLess(kf[0][1][0], kf[len(kf) // 3][1][0])   # the camera moves along the flight
        self.assertAlmostEqual(kf[5][2][1], 0.0, places=3)      # and looks along it (+x)
        self.assertIn("current_camera_offset", rocketcam.keyframe_cfg(kf[0][1], kf[0][2]))
