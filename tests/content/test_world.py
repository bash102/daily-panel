"""The child's world in prompts, and image subjects without private names."""

from __future__ import annotations

from hashlib import sha256

import pytest

from zozobox.content import prompts as P
from zozobox.content.world import image_subject, world_block
from zozobox.store.settings import ComfortThing


@pytest.fixture
def settings(store):
    s = store.settings
    s.child_name = "Ada"
    s.caregivers = ["Mama", "Nana"]
    s.friends = ["Mia"]
    s.comfort_things = [
        ComfortThing("Bunny", "a gray stuffed rabbit"),
        ComfortThing("Bear", "a brown stuffed bear"),
        ComfortThing("Lovey", ""),
        ComfortThing("Quilt", "a quilt Nana made"),
    ]
    s.places = ["the duck pond", "the library"]
    return s


# -- prompts ----------------------------------------------------------------


def test_empty_world_leaves_every_prompt_unchanged(store):
    """Hashes taken before the world was added."""
    world = world_block(store.settings)
    assert world == ""
    texts = {
        "generation": P.generation_system("Ada", world),
        "review": P.review_system("Ada", world),
        "story": P.story_prompt(["The Red Kite"], "sharing", "Ada", world),
        "coloring": P.coloring_prompt(["Happy Whale"], "Ada", world),
    }
    assert {k: sha256(t.encode()).hexdigest()[:16] for k, t in texts.items()} == {
        "generation": "22c670afb50ccabb",
        "review": "6b0c0017b4fa8977",
        "story": "45ddef7670765678",
        "coloring": "a6f333a606b1385b",
    }


def test_world_block_lists_every_entry(settings):
    lines = world_block(settings).splitlines()
    assert lines[0] == "Ada's world"
    for entry in ("Mama", "Nana", "Mia", "Bunny: a gray stuffed rabbit", "Bear: a brown stuffed bear",
                  "Lovey", "Quilt: a quilt Nana made", "the duck pond", "the library"):
        assert f"- {entry}" in lines


@pytest.mark.parametrize("name, heading", [
    ("caregivers", "Caregivers:"), ("friends", "Friends (other children):"),
    ("comfort_things", "Comfort things:"), ("places", "Places:"),
])
def test_a_missing_list_has_no_heading(settings, name, heading):
    assert heading in world_block(settings).splitlines()
    setattr(settings, name, [])
    block = world_block(settings)
    assert heading not in block
    assert block.count(":\n") == 3


def test_friends_are_not_mentioned_without_any(settings):
    settings.friends = []
    world = world_block(settings)
    assert world and "friend" not in world.lower()
    assert "friend" not in P.story_prompt([], "sharing", "Ada", world).lower()


def test_rules_with_a_world(settings):
    world = world_block(settings)
    rule_7 = (
        '7. No personal details: only the first name "Ada" and the people, comfort things and '
        "places listed under Ada's world. No surnames, street names, addresses, or other named "
        'people or specific real places. Everyday words such as "Mommy", "Grandpa", '
        '"a teddy bear", "the park" or "home" are fine.'
    )
    for text in (P.content_rules("Ada", world), P.generation_system("Ada", world),
                 P.review_system("Ada", world)):
        assert rule_7 in text.splitlines()
        assert text.count("\n7. ") == 1
        assert "real people other than those listed, or advertising" in text
    assert P.generation_system("Ada", world).endswith("\n\n" + world)
    assert P.review_system("Ada", world).endswith("\n\n" + world)


def test_story_and_coloring_prompts_with_a_world(settings):
    world = world_block(settings)
    assert (
        "You may include one person, one comfort thing or one place from Ada's world when it fits "
        "naturally. Most stories use one or none; never all of them."
    ) in P.story_prompt([], "sharing", "Ada", world)
    assert (
        "Now and then the subject can be one of Ada's comfort things or places. If it is a "
        "comfort thing, put its name in comfort_thing and describe it in subject without its name. "
        "Never put a person's name in subject."
    ) in P.coloring_prompt([], "Ada", world)


def test_coloring_schema_has_an_optional_comfort_thing():
    assert P.COLORING_SCHEMA["properties"]["comfort_thing"] == {"type": "string"}
    assert "comfort_thing" not in P.COLORING_SCHEMA["required"]


# -- image subjects ---------------------------------------------------------


@pytest.mark.parametrize("subject, thing, expected", [
    ("Bunny holding a balloon", "", "a gray stuffed rabbit holding a balloon"),
    ("the Bunny's birthday cake", "", "a gray stuffed rabbit birthday cake"),
    ("The Bunny’s birthday cake", "", "a gray stuffed rabbit birthday cake"),
    ("a brown bear with a balloon", "", "a brown bear with a balloon"),
    ("a rabbit with a balloon", "Bunny", "a gray stuffed rabbit"),
    ("a rabbit with a balloon", " bUNNY ", "a gray stuffed rabbit"),
    ("Lovey on a chair", "", "a soft toy on a chair"),
    ("a cloth", "Lovey", "a soft toy"),
    ("Mama and a big flower", "", "a friendly grown-up and a big flower"),
    ("her Nana’s hat", "", "a friendly grown-up’s hat"),
    ("Quilt on a bed", "", "a quilt a friendly grown-up made on a bed"),
    ("a blanket", "Quilt", "a quilt a friendly grown-up made"),
    ("a happy turtle", "Dragon", "a happy turtle"),
    ("Bunny on a bed", "Dragon", "a gray stuffed rabbit on a bed"),
    ("_Bunny_, (Bear)", "", "_a gray stuffed rabbit_, (a brown stuffed bear)"),
    ("a Bearcat", "", "a Bearcat"),
])
def test_image_subject(settings, subject, thing, expected):
    assert image_subject(subject, thing, settings) == expected


def test_no_lists_leave_the_subject_alone(store):
    assert image_subject("Bunny on  a bed", "Bunny", store.settings) == "Bunny on  a bed"


@pytest.mark.parametrize("name, subject, toy, person", [
    ("José", "José on a bed", "{} on a bed", "{} on a bed"),
    ("José", "Jose\u0301's bed", "{} bed", "{}'s bed"),  # decomposed accent
    ("Zoë", "the Zoë’s bed", "{} bed", "{}’s bed"),
    ("D'Arcy", "D’Arcy on a bed", "{} on a bed", "{} on a bed"),
    ("D’Arcy", "D'Arcy's bed", "{} bed", "{}'s bed"),
    ("Mr. B.", "a bed for Mr. B.", "a bed for {}", "a bed for {}"),
    ("Mr. B.", "Mr. B.'s bed", "{} bed", "{}'s bed"),
    ("Woof!", "Woof!’s bed", "{} bed", "{}’s bed"),
    ("Big Blue", "Big\n Blue on a bed", "{} on a bed", "{} on a bed"),
    ("The Bun", "The Bun on a bed", "{} on a bed", "{} on a bed"),
])
def test_awkward_names_are_replaced(store, name, subject, toy, person):
    s = store.settings
    s.comfort_things = [ComfortThing(name, "a plush pal")]
    assert image_subject(subject, "", s) == toy.format("a plush pal")
    s.comfort_things, s.caregivers = [], [name]
    assert image_subject(subject, "", s) == person.format("a friendly grown-up")


def test_longer_names_win_across_both_lists(store):
    s = store.settings
    s.caregivers = ["Nana", "Nana Bear"]
    s.comfort_things = [ComfortThing("Bear", "a brown cub"), ComfortThing("Bear Junior", "a cub")]
    assert image_subject("Nana Bear and Bear Junior", "", s) == "a friendly grown-up and a cub"


@pytest.mark.parametrize("friend, subject, expected", [
    ("Mia", "Mia and MIA\u2019s kite", "a friendly child and a friendly child\u2019s kite"),
    ("Mia Johnson", "Mia flying a kite", "a friendly child flying a kite"),
    ("Mia Johnson", "Mia Johnson flying a kite", "a friendly child flying a kite"),
    ("MIA", "Mia with a red balloon", "a friendly child with a red balloon"),
    ("McKenzie", "McKenzie, Mckenzie, MCKENZIE",
     "a friendly child, a friendly child, a friendly child"),
    ("rose", "a rose in a vase", "a rose in a vase"),
    ("rose", "Rose on a swing", "a friendly child on a swing"),
    ("J. Lee", "J. Lee and the letter J.", "a friendly child and the letter J."),
])
def test_friends_are_drawn_as_children(store, friend, subject, expected):
    store.settings.friends = [friend]
    assert image_subject(subject, "", store.settings) == expected


@pytest.mark.parametrize("subject, expected", [
    ("Nana on a swing", "a friendly grown-up on a swing"),
    ("Nana Rose on a swing", "a friendly child on a swing"),
    ("Sam on a swing", "a friendly grown-up on a swing"),
    ("Bear on a swing", "a brown cub on a swing"),
])
@pytest.mark.parametrize("typed", [str, str.lower])
def test_friends_come_last_when_a_name_is_on_several_lists(store, typed, subject, expected):
    s = store.settings
    s.caregivers = [typed("Nana"), typed("Sam")]
    s.comfort_things = [ComfortThing(typed("Bear"), "a brown cub")]
    s.friends = ["Nana Rose", "Sam", "Bear"]
    assert image_subject(subject, "", s) == expected


def test_replacement_text_is_not_a_template(store):
    store.settings.comfort_things = [ComfortThing("Bunny", r"a \1 rabbit \g \n")]
    assert image_subject("Bunny", "", store.settings) == r"a \1 rabbit \g \n"


@pytest.mark.parametrize("things, subject, thing, names", [
    # a description that names another thing, itself, or each other
    ([("Bunny", "a rabbit"), ("Crib", "Bunny's little bed")], "Crib", "", ["Bunny", "Crib"]),
    ([("Bunny", "a rabbit"), ("Crib", "Bunny's little bed")], "x", "Crib", ["Bunny", "Crib"]),
    ([("Bear", "Bear the bear")], "Bear", "Bear", ["Bear"]),
    ([("Bun", "Pip's friend"), ("Pip", "Bun's friend")], "Bun and Pip", "", ["Bun", "Pip"]),
    # a name completed by the words around an inserted description
    ([("Bunny", "a Big"), ("Big Blue", "")], "Bunny Blue bed", "", ["Bunny", "Big Blue"]),
    # a name that is part of the general wording
    ([("soft toy", "")], "a soft toy on a chair", "", ["soft toy"]),
    ([("Lovey", ""), ("toy", "")], "Lovey and a toy", "", ["Lovey", "toy"]),
])
def test_no_name_survives_a_replacement(store, things, subject, thing, names):
    store.settings.comfort_things = [ComfortThing(*t) for t in things]
    out = image_subject(subject, thing, store.settings)
    assert not [n for n in names if n in out], out


@pytest.mark.parametrize("caregivers, things, subject, thing, expected", [
    # a lowercase name inside its own description is an everyday word and stays
    ([], [("blanket", "a soft blue blanket")], "a blanket on a chair", "", "a blanket on a chair"),
    ([], [("blanket", "a soft blue blanket")], "a cat", "blanket", "a soft blue blanket"),
    (["Mama"], [("blanket", "a soft blue blanket")], "Mama's blanket", "",
     "a friendly grown-up's blanket"),
    (["nana"], [("quilt", "a quilt nana made")], "nana and a quilt", "",
     "a friendly grown-up and a quilt"),
    (["nana"], [("quilt", "a quilt nana made")], "a bed", "quilt",
     "a quilt a friendly grown-up made"),
    # every other name is still private
    ([], [("Bunny", "Bunny is a gray rabbit")], "Bunny on a bed", "",
     "a soft toy is a gray rabbit on a bed"),
    ([], [("Bunny", "Bunny is a gray rabbit")], "a bed", "Bunny", "a soft toy is a gray rabbit"),
    ([], [("lovey", "")], "lovey on a chair", "", "a soft toy on a chair"),
    ([], [("lovey", "a cloverlovey cloth")], "lovey", "", "a cloverlovey cloth"),
    (["nana"], [("nana", "a nana doll")], "nana on a bed", "", "a friendly grown-up on a bed"),
])
def test_everyday_words_stay_and_names_go(store, caregivers, things, subject, thing, expected):
    store.settings.caregivers = caregivers
    store.settings.comfort_things = [ComfortThing(*t) for t in things]
    assert image_subject(subject, thing, store.settings) == expected


@pytest.mark.parametrize("caregivers, things, subject, expected", [
    (["priya"], [], "priya, Priya and PRIYA",
     "a friendly grown-up, a friendly grown-up and a friendly grown-up"),
    (["priya"], [], "PRIYA'S hat", "a friendly grown-up's hat"),
    (["nana jo"], [], "Nana Jo and NANA JO", "a friendly grown-up and a friendly grown-up"),
    (["élodie"], [], "Élodie and E\u0301LODIE", "a friendly grown-up and a friendly grown-up"),
    (["d'arcy"], [], "D’arcy, D'Arcy and D'ARCY",
     "a friendly grown-up, a friendly grown-up and a friendly grown-up"),
    (["nana's friend"], [], "Nana's Friend on a bed", "a friendly grown-up on a bed"),
    ([], [("Bunny", "a gray rabbit")], "BUNNY on a bed", "a gray rabbit on a bed"),
    ([], [("lovey", "")], "Lovey on a chair", "a soft toy on a chair"),
    # fewer capitals than typed: an ordinary word
    ([], [("Bunny", "a gray rabbit")], "a bunny on a bed", "a bunny on a bed"),
    ([], [("Big Blue", "a whale")], "a Big blue bed", "a Big blue bed"),
    # everyday words stay, capitalized or not
    ([], [("blanket", "a soft blue blanket")], "Blanket on a BLANKET", "Blanket on a BLANKET"),
    # a lowercase name only capitalized in its description is still private
    ([], [("bunny", "Bunny the rabbit")], "bunny", "a soft toy the rabbit"),
    # the exact saved name wins over another name's capitalized form
    (["rose"], [("Rose", "a pink doll")], "Rose and rose", "a pink doll and a friendly grown-up"),
    (["Rose"], [("rose", "a pink doll")], "Rose and rose", "a friendly grown-up and a pink doll"),
    (["rose"], [("ROSE", "a pink doll")], "Rose and ROSE", "a friendly grown-up and a pink doll"),
])
def test_capitalized_forms_of_names(store, caregivers, things, subject, expected):
    store.settings.caregivers = caregivers
    store.settings.comfort_things = [ComfortThing(*t) for t in things]
    assert image_subject(subject, "", store.settings) == expected
