"""Exercise route SQL against a tiny in-memory results fixture."""

import re
import sqlite3

import pytest

from agent.tools import timescale_tools

BASE = "/api/v1/data"


@pytest.fixture
def catalogue(monkeypatch, client):
    db = sqlite3.connect(":memory:", check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE sessions(session_id, year, round_number, event_name, circuit, session_type);
        CREATE TABLE results(session_id, driver_id, driver_name, team, points);
        INSERT INTO sessions VALUES
        ('a',2024,1,'Bahrain','Sakhir','R'),('b',2024,2,'Saudi','Jeddah','R'),
        ('c',2024,1,'Bahrain','Sakhir','S'),('d',2024,2,'Saudi','Jeddah','Q'),
        ('e',2023,1,'Other','Other','R'),('f',2024,3,'No results','Empty','R');
        INSERT INTO results VALUES
        ('a','AAA','Driver A','Red',10),('a','BBB','Driver B','Blue',12),
        ('b','AAA','Driver A','Blue',4),('c','AAA','Driver A','Red',2),
        ('d','AAA','Driver A','Red',90),('e','AAA','Driver A','Red',98);
    """)

    class Pool:
        async def fetch(self, query, *args, timeout):
            sql = re.sub(r"::(int|text)", "", query)
            values = [args[int(idx) - 1] for idx in re.findall(r"\$(\d+)", sql)]
            return db.execute(re.sub(r"\$\d+", "?", sql), values).fetchall()

    monkeypatch.setattr(timescale_tools, "_pool", Pool())
    yield client
    db.close()


def test_race_pages(catalogue):
    page = catalogue.get(BASE + "/races?year=2024&limit=1").json()
    assert page["total"] == 2 and page["races"][0]["session_id"] == "b"
    empty = catalogue.get(BASE + "/races?year=2024&offset=20").json()
    assert empty["total"] == 2 and empty["races"] == []
    assert catalogue.get(BASE + "/races?limit=0").status_code == 422


def test_teams_and_drivers(catalogue):
    assert catalogue.get(BASE + "/teams?year=2024").json()["total"] == 2
    assert catalogue.get(BASE + "/drivers?year=2024&team=blue").json()["total"] == 2
    assert catalogue.get(BASE + "/drivers?year=2022").json()["drivers"] == []


def test_points(catalogue):
    prefix = BASE + "/standings/"
    drivers = catalogue.get(prefix + "drivers?year=2024").json()["standings"]
    assert [(r["driver_id"], r["points"]) for r in drivers] == [("AAA", 16), ("BBB", 12)]
    tie = catalogue.get(prefix + "drivers?year=2024&after_round=1").json()["standings"]
    assert [r["points_rank"] for r in tie] == [1, 1]
    teams = catalogue.get(prefix + "constructors?year=2024").json()["standings"]
    assert [(r["team"], r["points"]) for r in teams] == [("Blue", 16), ("Red", 12)]


def test_offline_is_distinct_from_empty(monkeypatch, client):
    monkeypatch.setattr(timescale_tools, "_pool", None)
    assert client.get(BASE + "/races").status_code == 503
