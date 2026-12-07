"""Facts we confirmed on official pages before making any guide."""

MUST_FIND = {
    "Spotify": {
        "5 test users": r"\b(5|five)\b[^.|]{0,50}users",
        "owner needs Premium": r"premium",
        "250k monthly users": r"250[,.]?(k|000)",
        "review up to six weeks": r"(six|6) weeks",
    },
    "Pipedrive": {
        "private app by direct link": r"private app[\s\S]{0,160}(link|share|any )",
        "demo video": r"video|recording",
        "privacy policy": r"privacy policy",
        "test credentials": r"test (credentials|account)",
    },
    "Gmail": {
        "100-user cap": r"\b100\b[^.|]{0,40}user",
        "7-day test tokens": r"(7|seven)[ -]days?",
        "security assessment": r"security assessment|CASA",
        "several weeks": r"weeks",
    },
}
