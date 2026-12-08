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

# Used by eval/stages.py. For each fact: the page it is on, and wording that shows a guide has it.
# Confirmed on these pages on December 8, 2026. We had never made a HubSpot guide, so that app is the fairest test.
KEY_FACTS = {
    "Pipedrive": {
        "commercial apps need approval": (r"developer-agreement", r"(?<!non-)(?<!non)commercial[^.]{0,140}(approv|review|submi)|(approv|review|submi)[^.]{0,140}(?<!non-)(?<!non)commercial"),
        "private apps are non-commercial": (r"developer-agreement", r"non-?commercial|(private app[^.]{0,120}without[^.]{0,20}commercial)"),
        "reviews are slow now": (r"approval-process|updating-the-existing", r"reviews? (are |is )?(currently )?tak(e|es|ing) longer"),
        "waits developers report": (r"devcommunity", r"(\d+\+?|two|three|four)[ -]*(more )?(weeks?|months?)|21 business days|around a month"),
        "drafts only work in a sandbox": (r"registering", r"sandbox"),
        "big changes need approval again": (r"developer-agreement|approval-process|updating", r"material change|(chang|updat)[^.]{0,80}(re-?submi|re-?approv|review|approval)"),
    },
    "Asana": {
        "review before outside customers": (r"publish-your-app", r"(beyond|outside|any|other)[^.]{0,80}(workspace|organi[sz]ation)[^.]{0,140}(review|submi)|(review|submi)[^.]{0,140}(beyond|outside|any|other)[^.]{0,60}(workspace|organi[sz]ation)"),
        "no review for internal tools": (r"publish-your-app", r"internal[^.|]{0,120}(not|no|without)[^.|]{0,60}review|review[^.|]{0,60}not (required|needed)[^.|]{0,60}internal"),
        "reply within a week": (r"publish-your-app", r"(one|a|1) week|7 days"),
        "the API is free": (r"api-terms", r"APIs?[^.]{0,60}free|free[^.]{0,40}API"),
        "charging for the API needs consent": (r"api-terms", r"charg[^.]{0,140}consent|consent[^.]{0,140}charg"),
        "extra review for app components": (r"publish-your-app", r"component[^.]{0,140}(security review|QA)|security review[^.]{0,140}component"),
    },
    "HubSpot": {
        "25 installs until listed": (r"manage-apps|install-limits|distribution", r"\b25\b[^.|]{0,50}(install|account)|install[^.|]{0,40}\b25\b"),
        "10 accounts for private apps": (r"manage-apps|install-limits|distribution", r"\b(10|ten)\b[^.|]{0,50}(account|customer|allow)"),
        "3 installs before listing": (r"listing-requirements", r"\b(3|three)\b[^.|]{0,50}install"),
        "first review in 10 business days": (r"listing-requirements", r"(10|ten) business days"),
        "up to 60 days in all": (r"listing-requirements", r"\b60[ -]days?"),
        "customer data cannot train AI": (r"developer-terms|changelog", r"\btrain"),
        "cannot charge for HubSpot features": (r"developer-terms", r"charg[^.]{0,120}(HubSpot|functionality|developer tools|solution|access)"),
    },
}
