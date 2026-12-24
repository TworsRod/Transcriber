"""Figures in notes and flashcards that were never said, typed or on a slide are pointed out (a small AI model can invent them)."""
from lt import factcheck, store, web

SAID = ("so say the payments are 12,000 dollars a year for five years at six percent the present value is about fifty thousand "
        "five hundred and forty eight. under I F R S sixteen you discount. the bonus is 20,000. carrying amount 480,000.")


def test_figures_that_were_said_in_digits_or_words_pass():
    notes = ("## Key points\n1. Payments $12,000 a year for 5 years at 6% -> PV 50,548 (IFRS 16)\n"
             "- Bonus 20k; carrying amount 480,000 (slide 14)\n- Stage 2 and 3 things")
    assert factcheck.unheard_figures(notes, SAID) == []
    spoken = "a hundred thousand, one point five million, zero point zero six, in twenty twenty six by the twenty first"
    assert factcheck.unheard_figures("100,000; $1.5m; 0.06; 2026; 21 March", spoken) == []


def test_invented_figures_are_listed_as_written():
    notes = "- Surplus 75,000; discount rate 6.5%; exempt below 5,000; IAS 17\n- Payments 12,000"
    assert factcheck.unheard_figures(notes, SAID) == ["75,000", "6.5%", "5,000", "17"]


def test_typed_points_count_as_heard(tmp_path):
    s = store.Session.create("ACC", "lecture", root=tmp_path)
    s.add_segment(0, 5, "the payments are twelve thousand", "Mic")
    s.write_text("my_notes.md", "[01:15] threshold is 5,000\n")
    assert factcheck.unheard_figures("12,000 and 5,000 and 75", web._heard(s)) == ["75"]
