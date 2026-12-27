"""Bundled, pre-vetted evergreen content (SPEC 7.1 fallback) and fixed phrases.

Texts here are written by hand and reviewed by people, so they skip the model
text review. `bootstrap` turns them into audio and images once (images still
go through the image safety check), stored under `media/evergreen/`. Served
copies still follow the store's parent-approval gate (SPEC 7.1). When
generation fails twice, or the safety gate rejects both attempts, the pipeline
serves a copy of one of these.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from ..store.settings import DEFAULT_CHILD_NAME, child_names


# -- fixed phrases (zozobox.engine.sources.PHRASES) ---------------------------

PHRASE_TEXTS: dict[str, str] = {
    # "Night night" was mispronounced by the TTS; the hyphenated form is not.
    "sleepy": "Shh, the box is sleeping. Night-night!",
    "sleepy_2": "The box is sleeping now. See you in the morning!",
    "sleepy_3": "Shh, it's sleepy time. Night-night, sweet dreams!",
    "printer_sleepy": "Oh! The printer is sleepy right now. Let's try again later.",
    "printer_sleepy_2": "Oops, the printer needs a little rest. Let's try again later.",
    "no_story_yet": "Your story is still being made. Come back soon!",
    "no_story_yet_2": "Your story isn't ready yet. Let's try again soon!",
    "print_not_ready": "That one is not ready yet. Let's try the next one!",
    "ask_mood": "How are you feeling today?",
    "ask_mood_2": "How do you feel right now?",
    "ask_mood_again": "Can you tell me one more time? How do you feel?",
    "you_feel_happy": "You feel happy! Yay!",
    "you_feel_mad": "You feel mad. That's okay. Let's take a big breath together.",
    "you_feel_sad": "You feel sad. That's okay. A big hug for you.",
    "you_feel_neutral": "You feel okay. Thank you for telling me!",
    "all_printed_today": "You got all your cards today! More tomorrow!",
    "all_printed_today_2": "That's all the cards for today. More cards tomorrow!",
    "all_printed_today_3": "All done with cards today! We'll have more tomorrow!",
    "here_is_your_card": "Here is your card!",
    "here_is_your_card_2": "Your card is coming out now!",
    "here_is_your_card_3": "Look, here comes your card!",
    "praise_great_job": "Great job!",
    "praise_well_done": "Well done!",
    "praise_you_did_it": "You did it!",
    "message_saved": "Got it! I saved your message!",
    "message_replaced": "Got it! I saved your new message instead of the last one!",
    "message_silent": "I didn't hear anything. Hold the button and try again!",
    "message_failed": "Oh no, that didn't work. Let's try again later.",
    "message_busy": "I'm still busy. Let's try again in a little bit.",
    "message_cancelled": "Okay, no message right now!",
    "no_one_to_send_to": "I can't send messages yet. Let's ask a grown-up for help.",
    "animal_cow": "That's a cow!",
    "animal_duck": "That's a duck!",
    "animal_sheep": "That's a sheep!",
    "animal_puppy": "That's a dog!",
    "animal_kitty": "That's a cat!",
    "animal_pig": "That's a pig!",
    "animal_horse": "That's a horse!",
    "animal_owl": "That's an owl!",
    "animal_frog": "That's a frog!",
    "animal_lion": "That's a lion!",
}

# Per-phrase voice style overrides (default: media.DEFAULT_VOICE_STYLE).
# The quiet-hours lines must sound sleepy, not cheerful.
PHRASE_VOICE_STYLES: dict[str, str] = {
    k: "quiet" for k in PHRASE_TEXTS if k == "sleepy" or k.startswith("sleepy_")
}


# -- stories -------------------------------------------------------------------

@dataclass(frozen=True)
class EvergreenStory:
    slug: str
    title: str
    value: str
    chunks: tuple[str, ...]

    @property
    def text(self) -> str:
        return " ".join(self.chunks)


# "{child}" and "{Child}" (starting a sentence) stand for the child's name: use stories(child).
STORIES: tuple[EvergreenStory, ...] = (
    EvergreenStory(
        "garden-helper", "{Child} the Garden Helper", "helping",
        (
            "One sunny morning, {child} put on little green boots. Today was garden day! "
            "Grandpa had a watering can, and {child} had a tiny one too.",
            "Splish, splash! {Child} watered the yellow flowers. Splish, splash! {Child} watered "
            "the round red tomatoes. A little ladybug said hello from a leaf.",
            "Then {child} helped carry the basket. It was a bit heavy, so {child} tried again, "
            "with two hands this time. Up it went! Grandpa clapped. You are a great helper!",
            "The flowers stood tall and happy. {Child} gave them a little wave. Thank you, "
            "garden, said {child}. And the sun smiled down on everyone.",
        ),
    ),
    EvergreenStory(
        "rainy-day-tower", "{Child} Builds a Tower", "trying again",
        (
            "Pitter, patter went the rain on the window. {Child} was cozy inside with a big "
            "box of blocks. Today, {child} wanted to build a tall, tall tower.",
            "One block, two blocks, three blocks. Wobble, wobble, tumble! The blocks fell "
            "down. Oh! said {child}. Then {child} took a big breath and smiled.",
            "Let's try again! This time {child} put the big blocks at the bottom and the little "
            "blocks on top. One, two, three, four, five! The tower stood up tall.",
            "Mommy came to see. Wow, {child}, you kept trying! {Child} felt proud and happy. "
            "Outside, the rain stopped, and a rainbow said hello.",
        ),
    ),
    EvergreenStory(
        "duck-pond", "{Child} Shares at the Pond", "sharing",
        (
            "{Child} and Daddy walked to the pond. {Child} had a little bag of duck food. Quack, "
            "quack! Three ducks came paddling over to say hello.",
            "The big duck got some food. The middle duck got some food. But the tiny duck "
            "was all the way at the back. {Child} saw the tiny duck.",
            "Here you go, little duck! {Child} gently tossed some food right to the tiny duck. "
            "Quack! said the tiny duck, as if to say thank you.",
            "Now every duck had a snack. Sharing makes everyone happy, said Daddy. {Child} "
            "waved bye-bye to the ducks, and they all said quack, quack, quack.",
        ),
    ),
    EvergreenStory(
        "thank-you-day", "{Child}'s Thank You Day", "gratitude",
        (
            "When {child} woke up, the sun was peeking in. Good morning, sun! Thank you for "
            "the light, said {child} with a big stretch and a yawn.",
            "At breakfast there were warm oats with banana. Thank you for breakfast, said "
            "{child}. Mommy smiled a big smile.",
            "At the park, a friend let {child} have a turn on the swing. Thank you, friend! "
            "Whee! Up and down, up and down went {child}.",
            "At bedtime, {child} hugged a soft teddy. Thank you for this happy day, {child} "
            "whispered. And {child} snuggled in, warm and cozy and glad.",
        ),
    ),
)


def stories(child: str) -> tuple[EvergreenStory, ...]:
    """STORIES with the child's name filled in."""
    names = child_names(child)
    unnamed = child == DEFAULT_CHILD_NAME

    def fill(text: str) -> str:
        if unnamed:
            text = text.replace("{Child} the ", "The ").replace(", {child},", ",")
        return text.format(**names)

    return tuple(replace(s, title=fill(s.title), chunks=tuple(map(fill, s.chunks)))
                 for s in STORIES)


# -- coloring themes -------------------------------------------------------------

@dataclass(frozen=True)
class EvergreenColoring:
    slug: str
    title: str
    subject: str
    intro: str


COLORING: tuple[EvergreenColoring, ...] = (
    EvergreenColoring("happy-turtle", "Happy Turtle", "a smiling turtle sitting on a small rock",
                      "Here is a happy turtle for you to color!"),
    EvergreenColoring("big-apple", "Big Apple", "one big apple with a leaf on top",
                      "Here is a big round apple for you to color!"),
    EvergreenColoring("little-train", "Little Train", "a friendly little toy train with round wheels",
                      "Choo choo! Here is a little train for you to color!"),
    EvergreenColoring("sunny-flower", "Sunny Flower", "one big flower with round petals and two leaves",
                      "Here is a pretty flower for you to color!"),
)


# -- letters -------------------------------------------------------------------

LETTER_SOUNDS: dict[str, str] = {
    "A": "ah", "B": "buh", "C": "kuh", "D": "duh", "E": "eh", "F": "fff", "G": "guh",
    "H": "huh", "I": "ih", "J": "juh", "K": "kuh", "L": "lll", "M": "mmm", "N": "nnn",
    "O": "oh", "P": "puh", "Q": "kwuh", "R": "rrr", "S": "sss", "T": "tuh", "U": "uh",
    "V": "vvv", "W": "wuh", "X": "ks", "Y": "yuh", "Z": "zzz",
}

# Hand-picked, concrete, drawable, cheerful words. The first two are drawn and
# printed (config.LETTER_CARD_WORDS); the voice says them all.
LETTER_WORDS: dict[str, tuple[str, ...]] = {
    "A": ("apple", "ant", "alligator"),
    "B": ("ball", "bear", "banana", "boat"),
    "C": ("cat", "car", "cup", "cookie"),
    "D": ("duck", "dog", "drum"),
    "E": ("egg", "elephant", "elbow"),
    "F": ("fish", "flower", "frog"),
    "G": ("goat", "grass", "gift"),
    "H": ("hat", "house", "horse"),
    "I": ("igloo", "ice cream", "insect"),
    "J": ("jar", "jam", "jellyfish"),
    "K": ("kite", "key", "kitten"),
    "L": ("leaf", "lamp", "lion"),
    "M": ("moon", "milk", "mouse"),
    "N": ("nest", "nose", "net"),
    "O": ("owl", "orange", "octopus"),
    "P": ("pig", "pear", "puppy"),
    "Q": ("queen", "quilt", "quack"),
    "R": ("rabbit", "rainbow", "rocket"),
    "S": ("sun", "sock", "star"),
    "T": ("tree", "truck", "turtle"),
    "U": ("umbrella", "unicorn"),
    "V": ("van", "violin", "vase"),
    "W": ("whale", "wagon", "water"),
    "X": ("xylophone",),  # x-ray drew skeletons, which the image review rejects
    "Y": ("yo-yo", "yak", "yogurt"),
    "Z": ("zebra", "zipper"),
}

LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def letter_intro(letter: str) -> str:
    L = letter.upper()
    return f"Today's letter is {L}! {L} says {LETTER_SOUNDS.get(L, L.lower())}!"


def word_prompt_text(letter: str, word: str) -> str:
    return f"{letter.upper()}... {word}! Can you say {word}?"
