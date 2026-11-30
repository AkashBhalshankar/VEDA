"""Opening websites and the weather card data."""

from veda.tools.sites import find_site, open_site, query_for, url_for, weather


def test_site_and_query_are_found():
    assert find_site("search youtube for lo-fi beats") == "youtube"
    assert query_for("search youtube for lo-fi beats", "youtube") == "lo-fi beats"
    assert url_for("youtube", "lo-fi beats") == "https://www.youtube.com/results?search_query=lo-fi+beats"
    assert url_for("gmail") == "https://mail.google.com"


def test_open_site_uses_only_listed_urls():
    opened = []
    text, data = open_site("play relaxing piano on youtube", opened.append)
    assert opened == ["https://www.youtube.com/results?search_query=relaxing+piano"] and "YouTube" in text
    assert data["site"] == "youtube" and data["query"] == "relaxing piano"
    text, data = open_site("open github", opened.append)
    assert opened[-1] == "https://github.com" and text == "Opening GitHub."
    text, data = open_site("directions to the airport", opened.append)
    assert opened[-1].startswith("https://www.google.com/maps/search/") and "airport" in opened[-1]
    assert data["site"] == "maps"
    text, data = open_site("open something odd", opened.append)
    assert data is None and "Which website" in text


WTTR = {"current_condition": [{"temp_C": "29", "FeelsLikeC": "31", "humidity": "60", "windspeedKmph": "11",
                               "weatherDesc": [{"value": "Partly cloudy "}]}],
        "weather": [{"maxtempC": "33", "mintempC": "22", "hourly": [{"chanceofrain": "10"}, {"chanceofrain": "55"}]}],
        "nearest_area": [{"areaName": [{"value": "Hyderabad"}]}]}


def test_weather_reads_city_and_builds_a_card():
    asked = []
    text, data = weather("what's the weather in Hyderabad today", get=lambda c: asked.append(c) or WTTR)
    assert asked == ["Hyderabad"] and data["temp_c"] == 29 and data["rain_chance"] == 55
    assert "29 degrees" in text and "chance of rain" in text and data["desc"] == "partly cloudy"


def test_weather_without_a_city_and_when_offline():
    asked = []
    weather("weather", city="Pune", get=lambda c: asked.append(c) or WTTR)
    assert asked == ["Pune"]

    def down(_c):
        raise OSError("no internet")
    text, data = weather("weather", get=down)
    assert "internet" in text and data is None


def test_weather_tomorrow_uses_the_next_day():
    tomorrow = {"maxtempC": "35", "mintempC": "24", "hourly": [{}, {}, {}, {}, {"chanceofrain": "70", "humidity": "80",
                "windspeedKmph": "20", "weatherDesc": [{"value": "Light rain"}]}]}
    wttr = {**WTTR, "weather": [WTTR["weather"][0], tomorrow]}
    text, data = weather("will it rain tomorrow in Hyderabad", get=lambda c: wttr)
    assert data["tomorrow"] is True and data["hi_c"] == 35 and data["desc"] == "light rain"
    assert text.startswith("Tomorrow in Hyderabad") and "70 percent" in text
