"""Character closet page (REQUIREMENTS C1-C6), written before the implementation.

Contract assumed here:
- jarvis.sprites: ITEM_INFO {name: (grade, slot)}, item_colors(name) -> set of
  colors used by the item's drawing, character_svg(equipped) -> str,
  icon_svg(name) -> str. Unknown names are ignored, not errors.
- create_app(..., rng=random.Random) is used for loot boxes.
- Routes: GET /closet[?slot=옷|바지|악세사리], POST /closet/open,
  POST /closet/equip (form: name), POST /closet/unequip (form: slot).
- models.unequip_item(state, slot) raises KeyError when nothing is worn there.
No network: the app never calls the LLM on these routes.
"""
import importlib
import random
from collections import defaultdict
from statistics import mean

import pytest

from jarvis import models
from jarvis.rewards import BOX_COST, GRADES, ITEM_POOL, SLOTS


def _need(name):
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as e:
        pytest.fail(f"{name} 미구현 ({e})")


def _no_llm(prompt):
    raise AssertionError("꾸미기 화면은 LLM을 부르면 안 됩니다")


def make_client(tmp_path, state=None, seed=3):
    web = _need("jarvis.web.app")
    path = tmp_path / "state.json"
    models.save(state or models.State(), path)
    app = web.create_app(path, complete=_no_llm, rng=random.Random(seed))
    app.config["TESTING"] = True
    return app.test_client(), path


def owned(*names):
    info = _need("jarvis.sprites").ITEM_INFO
    return [{"name": n, "grade": info[n][0], "slot": info[n][1]} for n in names]


# --- C1, C2: item set and drawings ------------------------------------------

def test_pool_has_36_items_with_expected_grade_counts():
    counts = {g: sum(len(ITEM_POOL[(g, s)]) for s in SLOTS) for g in GRADES}
    assert counts == {"일반": 11, "희귀": 10, "에픽": 8, "레전더리": 7}


def test_every_pool_item_has_drawing_and_icon():
    sprites = _need("jarvis.sprites")
    for (grade, slot), names in ITEM_POOL.items():
        for n in names:
            assert sprites.ITEM_INFO[n] == (grade, slot), n
            assert sprites.icon_svg(n).startswith("<svg"), n
            assert sprites.item_colors(n), n


def test_richer_grades_use_more_colors():
    sprites = _need("jarvis.sprites")
    by_grade = defaultdict(list)
    for n, (g, _) in sprites.ITEM_INFO.items():
        by_grade[g].append(len(sprites.item_colors(n)))
    means = [mean(by_grade[g]) for g in GRADES]
    assert means == sorted(means) and len(set(means)) == 4, means
    assert min(by_grade["레전더리"]) >= 10


def test_character_svg_layers_equipped_items_and_ignores_unknown():
    sprites = _need("jarvis.sprites")
    bare = sprites.character_svg({})
    dressed = sprites.character_svg({"옷": "가죽 재킷"})
    assert bare.startswith("<svg") and dressed != bare
    assert sprites.character_svg({"옷": "없는 아이템"}) == bare


# --- C3: page ---------------------------------------------------------------

def test_closet_page_shows_points_items_and_worn_item(tmp_path):
    s = models.State(points=120, xp=240)
    s.inventory = owned("가죽 재킷", "청바지")
    s.equipped = {"옷": "가죽 재킷"}
    client, _ = make_client(tmp_path, s)
    html = client.get("/closet").get_data(as_text=True)
    assert "꾸미기" in html and "120" in html
    assert "가죽 재킷" in html and "청바지" in html and "착용중" in html
    assert "<svg" in html


def test_slot_filter_shows_only_that_slot(tmp_path):
    s = models.State()
    s.inventory = owned("가죽 재킷", "청바지")
    client, _ = make_client(tmp_path, s)
    html = client.get("/closet?slot=바지").get_data(as_text=True)
    assert "청바지" in html and "가죽 재킷" not in html


def test_nav_links_to_closet(tmp_path):
    client, _ = make_client(tmp_path)
    assert "/closet" in client.get("/").get_data(as_text=True)


# --- C4: loot box -------------------------------------------------------------

def test_open_box_spends_points_and_adds_item(tmp_path):
    client, path = make_client(tmp_path, models.State(points=BOX_COST + 20))
    r = client.post("/closet/open", follow_redirects=True)
    s = models.load(path)
    assert r.status_code == 200
    assert s.points == 20 and len(s.inventory) == 1
    assert s.inventory[0]["name"] in r.get_data(as_text=True)


def test_open_box_without_points_changes_nothing(tmp_path):
    client, path = make_client(tmp_path, models.State(points=BOX_COST - 1))
    r = client.post("/closet/open", follow_redirects=True)
    s = models.load(path)
    assert "포인트가 부족" in r.get_data(as_text=True)
    assert s.points == BOX_COST - 1 and s.inventory == []


# --- C5: equip / unequip --------------------------------------------------------

def test_equip_then_unequip(tmp_path):
    s = models.State()
    s.inventory = owned("흰 티셔츠", "가죽 재킷")
    client, path = make_client(tmp_path, s)
    client.post("/closet/equip", data={"name": "흰 티셔츠"})
    client.post("/closet/equip", data={"name": "가죽 재킷"})
    assert models.load(path).equipped == {"옷": "가죽 재킷"}
    client.post("/closet/unequip", data={"slot": "옷"})
    assert models.load(path).equipped == {}


def test_equip_unowned_item_rejected(tmp_path):
    client, path = make_client(tmp_path)
    r = client.post("/closet/equip", data={"name": "천상의 날개"}, follow_redirects=True)
    assert "보유하지 않은" in r.get_data(as_text=True)
    assert models.load(path).equipped == {}


def test_unequip_empty_slot_raises():
    with pytest.raises(KeyError):
        models.unequip_item(models.State(), "옷")


# --- C6: closet leaves the study plan alone ----------------------------------------

def test_closet_actions_do_not_touch_plan_or_xp(tmp_path):
    s = models.State(points=BOX_COST * 2, xp=77)
    s.study = {"deadline": "2026-12-21", "daily_hours": 2, "goal_id": 1}
    s.tasks = [models.Task(5, 1, "스택", "2026-12-20", hours=2.0)]
    client, path = make_client(tmp_path, s)
    client.post("/closet/open")
    name = models.load(path).inventory[0]["name"]
    client.post("/closet/equip", data={"name": name})
    after = models.load(path)
    assert after.xp == 77 and after.study == s.study
    assert [t.title for t in after.tasks] == ["스택"] and not after.tasks[0].done
