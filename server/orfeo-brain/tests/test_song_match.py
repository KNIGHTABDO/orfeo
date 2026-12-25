"""The shared "same song?" rule and the YouTube candidate choice."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import music_ops  # noqa: E402
import song_match  # noqa: E402

SAME = [("Λ. Lové", "Lové"), ("Θ. Macarena", "macarena"), ("01 - Didi", "Didi"), ("Dreams - 2004 Remaster", "Dreams"),
        ("Dreams (Remastered 2011)", "Dreams"), ("Hello (Official Video)", "Hello"), ("Song (feat. X)", "Song"),
        ("Aïcha", "AICHA"), ("Song, Pt. II", "Song (Part 2)"), ("Song - Live at Wembley", "Song (Live)")]
DIFFERENT = [("Monkeys Spinning Monkeys (Part 2)", "Monkeys Spinning Monkeys"), ("Song (Acoustic)", "Song"),
             ("Song - Remix", "Song"), ("Monkeys Spinning Monkeys", "Monkeys"), ("Hello (Slowed)", "Hello"), ("?", "+")]


def video(title, seconds=200, uploader=""):
    return {"title": title, "duration": seconds, "uploader": uploader, "url": title}


class SongMatchTests(unittest.TestCase):
    def test_titles(self):
        for a, b in SAME:
            self.assertTrue(song_match.same_song(a, b), (a, b))
        for a, b in DIFFERENT:
            self.assertFalse(song_match.same_song(a, b), (a, b))

    def test_only_a_video_of_the_song_is_picked(self):
        def pick(artist, title, *videos):
            found = music_ops.pick_candidate(list(videos), artist, title)
            return found and found["title"]

        self.assertIsNone(pick("Kevin MacLeod", "Green Submarine Accountant", video("Kevin MacLeod - Russian Dance")))
        self.assertIsNone(pick("X", "Purple Tractor Lullaby", video("Purple Tractor Lullaby 9 hours", 32400)))
        for artist, title, found in [("Khaled", "عايشة", "الشاب خالد - عايشة"), ("M83", "Go", "M83 - Go (Audio)"),
                                     ("Ed Sheeran", "+", "Ed Sheeran + full song"),
                                     ("YOASOBI", "夜に駆ける", "YOASOBI夜に駆けるMV")]:
            self.assertEqual(pick(artist, title, video(found)), found)
        self.assertEqual(pick("Adele", "Hello", video("Hello (Official Audio)"), video("Adele - Hello")), "Adele - Hello")


if __name__ == "__main__":
    unittest.main()
