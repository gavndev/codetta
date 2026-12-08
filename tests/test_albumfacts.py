"""The facts beside an album's title: label, kind of release, edition, explicit, discs."""

from codetta.core.albumfacts import album_facts, edition


def test_edition_is_read_from_the_end_of_the_name():
    assert edition("Grand Theft Auto VI: The Album (deluxe edition)") == "Deluxe edition"
    assert edition("Rumours [2004 Remaster]") == "2004 Remaster"
    assert edition("In Rainbows") == ""
    assert edition("Songs (About You)") == ""  # a bracket that isn't an edition
    assert edition("(Deluxe) Something Else") == ""  # only at the end


def test_facts_from_tags():
    songs = [{"releasetype": ["album", "soundtrack"], "compilation": ["1"], "label": ["Atlantic"], "itunesadvisory": ["1"],
              "discnumber": ["1/2"], "date": ["2026-11-20"], "media": ["CD"], "originaldate": ["2026-11-20"]},
             {"itunesadvisory": ["0"], "discnumber": ["2/2"]}]
    f = album_facts("The Album (deluxe edition)", songs)
    assert f == {"labels": ["Atlantic"], "types": ["soundtrack", "compilation"], "edition": "Deluxe edition", "explicit": "explicit",
                 "discs": 2, "media": "CD", "date": "2026-11-20", "original": ""}


def test_plain_album_says_little():
    f = album_facts("Rumours", [{"releasetype": ["album"], "discnumber": ["1"], "date": ["2004"], "originaldate": ["1977-02-04"]}])
    assert f["types"] == [] and f["discs"] == 0 and f["explicit"] == "" and f["date"] == "" and f["original"] == "1977"
    assert album_facts("Nothing", [])["labels"] == []
    assert album_facts("Kids", [{"itunesadvisory": ["2"]}, {"itunesadvisory": ["2"]}])["explicit"] == "clean"
    assert album_facts("One label, with a comma", [{"label": ["Rough Trade, Ltd."]}])["labels"] == ["Rough Trade, Ltd."]
