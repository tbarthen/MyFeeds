from src.app import color_market_moves


def test_colors_arrows_and_signed_numbers():
    html = str(color_market_moves("NASDAQ 24,026.10 ▲ +200.07 (+0.84%)"))
    assert '<span class="move-up">▲</span>' in html
    assert '<span class="move-up">+200.07</span>' in html
    assert '<span class="move-up">+0.84%</span>' in html
    assert "24,026.10" in html and 'move-up">24' not in html


def test_colors_losses_red():
    html = str(color_market_moves("▼ Losers\nAGXI  Ace Green $   75.00 -42.3%"))
    assert '<span class="move-down">▼</span>' in html
    assert '<span class="move-down">-42.3%</span>' in html


def test_ignores_hyphenated_words_and_dates():
    html = str(color_market_moves("COVID-19 on 2026-12-08, pages 10-20"))
    assert "move-" not in html


def test_escapes_html():
    html = str(color_market_moves("<script>+5%"))
    assert "&lt;script&gt;" in html
    assert '<span class="move-up">+5%</span>' in html


def test_handles_none():
    assert str(color_market_moves(None)) == ""
