"""Offline checks for the Shanghai observation decoder and bounded HTTP read."""
from dataclasses import FrozenInstanceError
from io import BytesIO
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "omniverse/scripts"))
import shanghai_metar as metar  # noqa: E402


NOW = 1797584400
SAMPLE = dict(icaoId="ZSPD", obsTime=NOW, wdir=30, wspd=16, visib=3.73, wxString="-RA",
              rawOb="METAR ZSPD 180900Z 03008MPS 6000 -RA SCT020 09/07 Q1028 NOSIG",
              cover="SCT", clouds=[{"cover": "SCT", "base": 2000}])


class MetarTests(unittest.TestCase):
    def test_sample_and_units(self):
        obs = metar.decode([SAMPLE], NOW)
        self.assertEqual((obs.station, obs.observed_at, obs.label, obs.rain), ("ZSPD", NOW, "小雨", "light"))
        self.assertAlmostEqual(obs.wind_mps, 16 * 1852 / 3600)
        self.assertAlmostEqual(obs.visibility_m, 6000, delta=5)
        self.assertTrue(.375 <= obs.cloud <= .5)
        with self.assertRaises(FrozenInstanceError):
            obs.wind_mps = 0

    def test_weather_groups(self):
        for code, label, grade in (
            ("-RA BR", "小雨", "light"), ("RA", "中雨", "medium"), ("+RA", "大雨", "heavy"),
            ("+TSRA BR", "强雷阵雨", "torrential"), ("+SHRA", "强阵雨", "torrential"),
            ("TSRA", "雷阵雨", "heavy"), ("-SHRA", "阵雨", "light"), ("DZ", "毛毛雨", "light"),
            ("FZRA", "冻雨", "medium"), ("GS", "小冰雹", None), ("PL", "冰粒", None),
            ("FG", "雾", None), ("HZ", "霾", None), ("VCSH", "多云", None),
        ):
            with self.subTest(code=code):
                obs = metar.decode([dict(SAMPLE, wxString=code)], NOW)
                self.assertEqual((obs.label, obs.rain, obs.snow), (label, grade, None))

    def test_snow_intensity_and_mixed_precipitation(self):
        for code, label, grade in (
            ("-SN BR", "小雪", "light"), ("SN", "中雪", "medium"), ("+SN", "大雪", "heavy"),
            ("-SHSN", "阵雪", "light"), ("SHSN", "阵雪", "medium"), ("+SHSN", "强阵雪", "torrential"),
            ("+TSSN", "强雷阵雪", "torrential"), ("SG", "米雪", "light"),
            ("RASN", "雨夹雪", "medium"), ("-SNRA", "雨夹雪", "light"), ("RA +SN", "雨夹雪", "heavy"),
        ):
            with self.subTest(code=code):
                obs = metar.decode([dict(SAMPLE, wxString=code)], NOW)
                self.assertEqual((obs.label, obs.rain, obs.snow), (label, None, grade))
        for code in ("VCSH", "BLSN", "RESN", "TEMPO +SN", "NOSIG RMK SN"):
            obs = metar.decode([dict(SAMPLE, wxString=None, rawOb=code)], NOW)
            self.assertIsNone(obs.snow)

    def test_clear_sky_forecast_and_obscuration(self):
        clear = dict(SAMPLE, rawOb="METAR ZSPD 180900Z 00000MPS CAVOK 08/03 Q1012 TEMPO +TSRA",
                     cover=None, clouds=[], wxString=None, visib="6+", wspd=0)
        obs = metar.decode([clear], NOW)
        self.assertEqual((obs.label, obs.rain, obs.cloud, obs.visibility_m, obs.wind_mps),
                         ("晴", None, 0., 10000., 0.))
        dark = dict(SAMPLE, wxString=None, rawOb="RERA BECMG -RA", visib="10+", wspd=68,
                    clouds=[{"cover": "FEW"}, {"cover": "OVC"}])
        obs = metar.decode([dark], NOW)
        self.assertEqual((obs.label, obs.rain, obs.cloud, obs.wind_mps), ("阴", None, 1., 20.))
        self.assertAlmostEqual(obs.visibility_m, 16093.44)
        self.assertEqual(metar.decode([dict(SAMPLE, wxString=None)], NOW).rain, "light")

    def test_station_preference_and_time_window(self):
        fallback = dict(SAMPLE, icaoId="ZSSS")
        older = dict(SAMPLE, obsTime=NOW - metar.MAX_AGE)
        preferred = dict(SAMPLE, obsTime=NOW - 300)
        for records in ([preferred, fallback, older], [older, fallback, preferred]):
            obs = metar.decode(records, NOW)
            self.assertEqual((obs.station, obs.observed_at), ("ZSPD", NOW - 300))
        self.assertEqual(metar.decode([older, fallback], NOW).station, "ZSPD")
        self.assertEqual(metar.decode([older, fallback], NOW + 1).station, "ZSSS")

    def test_invalid_reports_do_not_win_or_fabricate_sunshine(self):
        records = [None, {}, dict(icaoId="ZSPD", obsTime=NOW), dict(SAMPLE, icaoId="KJFK"),
                   dict(SAMPLE, obsTime=NOW - metar.MAX_AGE - 1), dict(SAMPLE, obsTime=NOW + 600),
                   dict(SAMPLE, wspd=-1), dict(SAMPLE, visib="NaN"), dict(SAMPLE, wspd=float("inf"))]
        for malformed in (None, {}, [], records):
            with self.assertRaises(ValueError):
                metar.decode(malformed, NOW)
        self.assertEqual(metar.decode(records + [dict(SAMPLE, icaoId="ZSSS")], NOW).station, "ZSSS")

    @patch.object(metar.time, "time", return_value=NOW)
    @patch.object(metar, "urlopen")
    def test_fetch(self, opener, _clock):
        opener.return_value = BytesIO(json.dumps([SAMPLE]).encode())
        self.assertEqual(metar.fetch(), metar.decode([SAMPLE], NOW))
        request, = opener.call_args.args
        self.assertTrue(request.full_url.startswith("https://aviationweather.gov/api/data/metar?"))
        self.assertEqual(request.get_header("User-agent"), "SmartPort-RTG-DigitalTwin/1.0")
        self.assertLessEqual(opener.call_args.kwargs["timeout"], 7)
        self.assertNotIn("context", opener.call_args.kwargs)
        for content in (b"{", b"[]", b" " * 65537 + json.dumps([SAMPLE]).encode()):
            opener.return_value = BytesIO(content)
            with self.assertRaises(ValueError):
                metar.fetch()
        opener.side_effect = HTTPError(request.full_url, 503, "offline", {}, None)
        with self.assertRaises(HTTPError):
            metar.fetch()
